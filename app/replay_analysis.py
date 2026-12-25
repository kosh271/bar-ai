"""Multi-replay and match log analysis engine and CLI for BAR AI Studio."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import statistics
import sys
from typing import Any

from . import discovery, headless, installation, settings, studio_replays

_RUN_ID_RE = re.compile(r"(?:match|smoke)-[a-zA-Z0-9_-]{1,64}")
_REPLAY_FILE_RE = re.compile(r"[^/\\:\x00-\x1f]{1,255}\.sdfz", re.IGNORECASE)
_EXPERIMENT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_REPLAY_DEMO_RE = re.compile(r"demos/([^/\\:\x00-\x1f]+\.sdfz)", re.IGNORECASE)
_FRAMED_PREFIX_RE = re.compile(r"^(?:\[t=[^\]]+\]\s*)?(?:\[f=(-?\d+)\]\s*)?")
_FRAME_ONLY_RE = re.compile(r"^(?:\[t=[^\]]+\]\s*)?\[f=(-?\d+)\]\s*")

_MAX_RESULT_BYTES = 8 * 1024 * 1024
_MAX_EXPERIMENT_BYTES = 32 * 1024 * 1024
_MAX_LOG_BYTES = 32 * 1024 * 1024
_MAX_HISTORY_BYTES = 16 * 1024 * 1024
_MAX_PATTERN_LEN = 256

_VALID_SOURCES = {"replays", "matches", "both"}
_VALID_MODES = {"", "pvp", "vs-ai", "ai-vs-ai"}

# Noisy BAR/Recoil startup warnings unrelated to AI behavior.
_NOISY_ENGINE_RE = re.compile(
    r"WeaponDefs:\s*Unknown tag\b"
    r"|\[CreateYardMap\]"
    r"|\[LoadSoundFile\]"
    r"|gui_pip\.lua"
    r"|\[CSMFReadMap::"
    r"|\[CCEG::Load\]"
    r"|\[NanoParticles\]"
    r"|\[RmlUi\]"
    r"|\[Start Position Suggestions\]"
    r"|\[MouseHandler::ReplaceMouseCursor\]"
    r"|removed ceg_test_projectile"
    r"|key \"AdvSky\" is deprecated"
    r"|atmosphere\.skyDir"
    r"|Shadows are disabled"
    r"|KEYSYMS\.ESCAPE is deprecated"
    r"|Should not use customcmds\.h\.lua",
    re.IGNORECASE,
)

_LOG_PRESETS: dict[str, re.Pattern[str]] = {
    "ai_errors": re.compile(
        r"\(\d+,\s*\d+\)\s*:\s*(?:ERR|WARN)\b"
        r"|fix compilation errors"
        r"|script:\s*unable to add section"
        r"|ai script:.*is missing!"
        r"|skirmish ai\s+\S+\s+not found!"
        r"|\[FetchSkirmishAILibrary\]\s*unknown skirmish ai\b"
        r"|problem with a skirmish ai"
        r"|skirmish\s*ai.*(?:error|exception|crash)"
        r"|(?:null pointer|index out of bounds|exception).*in\s+['\"]?[\w./-]+\.as\b",
        re.IGNORECASE,
    ),
    "ai_events": re.compile(
        r"Skirmish AI\s*<[^>]+>:\s*(?:Load script|Selected factory|Initiali[sz]ed|switch(?:ed|ing)? factory|factory switch|selected opener|opener)\b",
        re.IGNORECASE,
    ),
    "tactical": re.compile(
        r"Studio tactical (?:experience|shots):|Studio match GameOver frame:",
        re.IGNORECASE,
    ),
    "engine_errors": re.compile(
        r"\b(?:error|sync error|desync)\b|has crashed|Error in \w+\(",
        re.IGNORECASE,
    ),
    "gameover": re.compile(
        r"Studio match GameOver frame:|GameOver|Winner:|team\s+\d+\s+stats:",
        re.IGNORECASE,
    ),
}

_STAT_KEYS = (
    "metal_produced",
    "energy_produced",
    "metal_used",
    "energy_used",
    "metal_excess",
    "energy_excess",
    "damage_dealt",
    "damage_received",
    "units_produced",
    "units_killed",
    "units_died",
    "energy_stall_sec",
    "metal_stall_sec",
    "any_stall_sec",
    "mex_active",
    "mex_lost",
)


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _ratio(numerator: float | None, denominator: float | None, digits: int = 3) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(float(numerator) / float(denominator), digits)


def _pct(numerator: float | None, denominator: float | None, digits: int = 1) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(100.0 * float(numerator) / float(denominator), digits)


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 2)
    pos = (len(ordered) - 1) * pct
    low = int(math.floor(pos))
    high = int(math.ceil(pos))
    if low == high:
        return round(float(ordered[low]), 2)
    weight = pos - low
    return round(float(ordered[low] * (1 - weight) + ordered[high] * weight), 2)


def _parse_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(text).timestamp()
        except ValueError:
            pass
    return 0.0


def _iso_from_epoch(epoch: float | None) -> str | None:
    if epoch is None or epoch <= 0:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds")


def resolve_bar_root(
    repo_root: str | Path,
    bar_root: str | Path | None = None,
    settings_path: Path | None = None,
) -> Path | None:
    """Resolve the configured or auto-discovered BAR installation root without mutating anything."""
    repo = Path(repo_root).expanduser().resolve()
    if bar_root is not None and str(bar_root).strip():
        candidate = Path(bar_root).expanduser().resolve()
        return candidate if (candidate / "data").is_dir() else candidate
    cfg_path = settings_path or (repo / "data" / "settings.json")
    configured = settings.load_settings(cfg_path)
    if configured is not None:
        return Path(configured.bar_root).expanduser()
    default_root = discovery.default_root()
    if default_root is not None and (default_root / "data").is_dir():
        return default_root
    return None


def _validate_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError("Invalid match run_id.")
    return run_id


def _validate_replay_file(filename: str) -> str:
    if (
        not isinstance(filename, str)
        or not _REPLAY_FILE_RE.fullmatch(filename)
        or Path(filename).name != filename
    ):
        raise ValueError("Invalid replay filename.")
    return filename


def _validate_experiment_id(experiment_id: str) -> str:
    if not isinstance(experiment_id, str) or not _EXPERIMENT_ID_RE.fullmatch(experiment_id):
        raise ValueError("Invalid experiment_id.")
    return experiment_id


def _read_json_artifact(base: Path, *parts: str, max_bytes: int) -> dict | None:
    try:
        with headless.open_artifact(base, *parts) as stream:
            raw = stream.read(max_bytes + 1)
    except (FileNotFoundError, headless.MatchError, OSError):
        return None
    if len(raw) > max_bytes:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _history_index(repo_root: Path) -> dict[str, dict]:
    """Map run_dir -> metadata from data/studio-matches/matches/history.json if present."""
    data = _read_json_artifact(repo_root, "data", "studio-matches", "matches", "history.json", max_bytes=_MAX_HISTORY_BYTES)
    if not data or not isinstance(data.get("entries"), list):
        return {}
    by_run: dict[str, dict] = {}
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            continue
        run_dir = entry.get("run_dir")
        if isinstance(run_dir, str) and run_dir:
            by_run[run_dir] = entry
        series = entry.get("series")
        if isinstance(series, dict) and isinstance(series.get("games"), list):
            for game in series["games"]:
                if not isinstance(game, dict):
                    continue
                game_run = game.get("run_dir") or (game.get("logs") or {}).get("run_id")
                if isinstance(game_run, str) and game_run:
                    by_run[game_run] = {
                        "timestamp": entry.get("timestamp"),
                        "projects": entry.get("projects", []),
                        "game": entry.get("game"),
                        "engine": entry.get("engine"),
                    }
    return by_run


def _extract_infolog_series(repo_root: Path, run_id: str, team_count: int) -> dict[int, list[dict]]:
    """Parse periodic 'Team N stats:' lines from infolog.txt into per-team time series."""
    try:
        with headless.open_artifact(repo_root, "data", "studio-matches", "matches", run_id, "infolog.txt") as stream:
            raw = stream.read(_MAX_LOG_BYTES + 1)
    except (FileNotFoundError, headless.MatchError, OSError):
        return {}
    if len(raw) > _MAX_LOG_BYTES:
        raw = raw[:_MAX_LOG_BYTES]
    text = raw.decode("utf-8", errors="replace")
    per_team: dict[int, dict[int, dict[str, float]]] = {}
    for line in text.splitlines():
        frame_match = _FRAME_ONLY_RE.match(line)
        if not frame_match:
            continue
        frame = int(frame_match.group(1))
        if frame < 0:
            continue
        message = line[frame_match.end():].strip()
        parsed = headless._team_log_stats(message)
        if not parsed:
            continue
        team_id, stats = parsed
        if team_id < max(team_count, 1):
            per_team.setdefault(team_id, {})[frame] = stats
    result: dict[int, list[dict]] = {}
    for team_id, frames in per_team.items():
        result[team_id] = [
            {"seconds": frame / 30.0, "stats": frames[frame]}
            for frame in sorted(frames)
        ]
    return result


def _normalize_studio_match(
    repo_root: Path,
    run_id: str,
    *,
    need_series: bool = False,
    include_diagnostics: bool = False,
    history_entry: dict | None = None,
) -> dict | None:
    run_id = _validate_run_id(run_id)
    payload = _read_json_artifact(
        repo_root, "data", "studio-matches", "matches", run_id, "result.json", max_bytes=_MAX_RESULT_BYTES
    )
    if payload is None:
        return None
    try:
        stat_result = headless.artifact_stat(repo_root, "data", "studio-matches", "matches", run_id, "result.json")
        file_mtime = stat_result.st_mtime
    except (headless.MatchError, OSError):
        file_mtime = 0.0

    raw_ts = payload.get("timestamp") or (history_entry or {}).get("timestamp")
    ts_epoch = _parse_timestamp(raw_ts) or file_mtime
    timestamp_iso = raw_ts if isinstance(raw_ts, str) and raw_ts.strip() else _iso_from_epoch(ts_epoch)

    players_meta = payload.get("players") if isinstance(payload.get("players"), list) else []
    telemetry = payload.get("telemetry") if isinstance(payload.get("telemetry"), dict) else {}
    telem_teams = telemetry.get("teams") if isinstance(telemetry.get("teams"), list) else []

    teams: list[dict] = []
    sides_map: dict[int, dict] = {}
    count = max(len(players_meta), len(telem_teams))
    for idx in range(count):
        p = players_meta[idx] if idx < len(players_meta) and isinstance(players_meta[idx], dict) else {}
        t = telem_teams[idx] if idx < len(telem_teams) and isinstance(telem_teams[idx], dict) else {}
        ally = p.get("ally")
        if type(ally) is not int:
            side_val = t.get("side")
            ally = (side_val - 1) if type(side_val) is int and side_val >= 1 else 0
        short_name = str(p.get("short_name") or t.get("ai") or "")
        version = str(p.get("version") or "")
        profile = str(p.get("profile") or t.get("profile_requested") or t.get("profile_loaded") or "")
        display_name = str(p.get("name") or t.get("ai") or short_name or f"AI{idx}")
        faction = str(p.get("faction") or t.get("faction") or "")
        bot_detail = {
            "name": display_name,
            "short_name": short_name,
            "version": version,
            "profile": profile,
        }
        stats = dict(t.get("stats")) if isinstance(t.get("stats"), dict) else {}
        team_entry = {
            "team": idx,
            "ally_team": ally,
            "faction": faction,
            "players": [],
            "bots": [display_name],
            "bot_details": [bot_detail],
            "stats": stats,
        }
        teams.append(team_entry)
        side = sides_map.setdefault(ally, {"ally_team": ally, "players": [], "bots": [], "bot_details": []})
        side["bots"].append(display_name)
        side["bot_details"].append(bot_detail)

    end_frame = telemetry.get("end_frame")
    duration_seconds = round(end_frame / 30.0, 2) if isinstance(end_frame, (int, float)) and end_frame >= 0 else None

    winning_sides = payload.get("winning_sides")
    finish_cause = payload.get("finish_cause")
    raw_outcome = payload.get("outcome")
    winners: list[int] | None = None
    if isinstance(winning_sides, list) and all(type(s) is int for s in winning_sides):
        winners = list(winning_sides)
    elif raw_outcome == "side1":
        winners = [0]
    elif raw_outcome == "side2":
        winners = [1]
    elif raw_outcome == "draw":
        winners = []

    if winners is not None:
        if len(winners) == 1 and winners[0] == 0:
            outcome = "side1"
        elif len(winners) == 1 and winners[0] == 1:
            outcome = "side2"
        elif len(winners) == 1:
            outcome = f"side{winners[0] + 1}"
        else:
            outcome = "draw"
    elif finish_cause == "simulated_limit" or raw_outcome == "timeout":
        outcome = "timeout"
    elif finish_cause in {"failed", "cancelled"} or raw_outcome in {"failed", "cancelled"} or "smoke_passed" in payload and not payload.get("smoke_passed"):
        outcome = "failed"
    else:
        outcome = str(raw_outcome or "unknown")

    replays = payload.get("replays") if isinstance(payload.get("replays"), list) else []
    demo_names = []
    for item in replays:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            m = _REPLAY_DEMO_RE.fullmatch(item["path"])
            if m:
                demo_names.append(m.group(1))

    timeline_source = "none"
    if need_series:
        demo_loaded = False
        for demo_name in demo_names:
            try:
                demo = studio_replays.read_replay_artifact(
                    repo_root, "data", "studio-matches", "matches", run_id, "demos", demo_name,
                    details=True, include_series=True, include_ai_only=True, include_bot_details=True,
                )
            except (ValueError, headless.MatchError, OSError):
                demo = None
            if demo and demo.get("has_stats"):
                demo_by_team = {t["team"]: t for t in demo.get("teams", [])}
                for team in teams:
                    dt = demo_by_team.get(team["team"])
                    if dt and dt.get("series"):
                        team["series"] = dt["series"]
                        team["stats"] = dt.get("stats", team["stats"])
                        demo_loaded = True
                if demo.get("game_seconds") and duration_seconds is None:
                    duration_seconds = float(demo["game_seconds"])
                if demo_loaded:
                    timeline_source = "demo_sdfz"
                    break
        if not demo_loaded:
            infolog_series = _extract_infolog_series(repo_root, run_id, len(teams))
            if any(infolog_series.values()):
                for team in teams:
                    seq = infolog_series.get(team["team"], [])
                    if seq:
                        # Append final result.json totals if later than the last infolog sample.
                        if duration_seconds is not None and team["stats"] and duration_seconds > seq[-1]["seconds"] + 0.5:
                            seq.append({"seconds": duration_seconds, "stats": team["stats"]})
                        team["series"] = seq
                        if not team["stats"]:
                            team["stats"] = seq[-1]["stats"]
                timeline_source = "infolog_stats"
            elif any(team["stats"] for team in teams):
                t_end = duration_seconds if duration_seconds is not None else 0.0
                for team in teams:
                    if team["stats"]:
                        team["series"] = [{"seconds": t_end, "stats": team["stats"]}]
                timeline_source = "result_totals"

    projects = payload.get("projects")
    if not isinstance(projects, list) and history_entry and isinstance(history_entry.get("projects"), list):
        projects = history_entry["projects"]
    projects = projects if isinstance(projects, list) else []

    record: dict[str, Any] = {
        "ref_type": "match",
        "id": run_id,
        "run_id": run_id,
        "replay_file": demo_names[0] if demo_names else None,
        "has_demo": bool(demo_names),
        "map": str(payload.get("map") or ""),
        "game": str(payload.get("game") or (history_entry or {}).get("game") or ""),
        "engine": str(payload.get("engine") or (history_entry or {}).get("engine") or ""),
        "timestamp": timestamp_iso,
        "timestamp_epoch": ts_epoch,
        "mode": "ai-vs-ai",
        "duration_seconds": duration_seconds,
        "elapsed_seconds": payload.get("elapsed_seconds"),
        "winners": winners,
        "outcome": outcome,
        "experiment_id": payload.get("experiment_id"),
        "experiment_game_index": payload.get("experiment_game_index"),
        "projects": [p.get("project") for p in projects if isinstance(p, dict) and p.get("project")],
        "teams": teams,
        "sides": [sides_map[k] for k in sorted(sides_map)],
        "has_stats": any(bool(t["stats"]) or bool(t.get("series")) for t in teams),
        "timeline_source": timeline_source,
        "ai_script_errors": int(telemetry.get("ai_script_errors") or 0),
        "ai_script_warnings": int(telemetry.get("ai_script_warnings") or 0),
    }
    if include_diagnostics:
        raw_errors = payload.get("errors") if isinstance(payload.get("errors"), list) else []
        filtered_errors: list[str] = []
        seen_err: set[str] = set()
        for line in raw_errors:
            if not isinstance(line, str):
                continue
            stripped = _FRAMED_PREFIX_RE.sub("", line.strip())
            if _NOISY_ENGINE_RE.search(stripped):
                continue
            if stripped not in seen_err:
                seen_err.add(stripped)
                filtered_errors.append(line.strip())
        team_diag = []
        for t in telem_teams:
            if not isinstance(t, dict):
                continue
            team_diag.append({
                "team": t.get("team"),
                "side": t.get("side"),
                "ai": t.get("ai"),
                "profile_requested": t.get("profile_requested"),
                "profile_loaded": t.get("profile_loaded"),
                "factory": t.get("factory"),
                "opener": t.get("opener"),
                "factory_switches": t.get("factory_switches", []),
                "tactical_launchers": t.get("tactical_launchers", []),
                "ai_script_errors": t.get("ai_script_errors", 0),
                "ai_script_warnings": t.get("ai_script_warnings", 0),
            })
        record["diagnostics"] = {
            "ai_telemetry": team_diag,
            "filtered_errors": filtered_errors[:50],
            "filtered_error_count": len(filtered_errors),
            "raw_error_count": len(raw_errors),
        }
    return record


def _normalize_demo_replay(
    bar_root: Path,
    filename: str,
    *,
    need_series: bool = False,
) -> dict | None:
    filename = _validate_replay_file(filename)
    try:
        demo = studio_replays.read_replay_artifact(
            bar_root, "data", "demos", filename,
            details=True, include_series=need_series, include_ai_only=True, include_bot_details=True,
        )
    except (ValueError, headless.MatchError, OSError):
        return None
    if demo is None:
        return None
    winners = demo.get("winners")
    if isinstance(winners, list):
        if len(winners) == 1 and winners[0] == 0:
            outcome = "side1"
        elif len(winners) == 1 and winners[0] == 1:
            outcome = "side2"
        elif len(winners) == 1:
            outcome = f"side{winners[0] + 1}"
        else:
            outcome = "draw"
    else:
        outcome = "unknown"

    teams = demo.get("teams", [])
    duration_seconds = demo.get("game_seconds")
    if duration_seconds is None:
        sample_secs = [t.get("sample_seconds") for t in teams if isinstance(t.get("sample_seconds"), (int, float))]
        if sample_secs:
            duration_seconds = max(sample_secs)

    ts_epoch = float(demo.get("timestamp") or 0)
    return {
        "ref_type": "replay",
        "id": filename,
        "run_id": None,
        "replay_file": filename,
        "has_demo": True,
        "map": demo.get("map", ""),
        "game": demo.get("game", ""),
        "engine": demo.get("engine", ""),
        "timestamp": _iso_from_epoch(ts_epoch),
        "timestamp_epoch": ts_epoch,
        "mode": demo.get("mode", ""),
        "duration_seconds": float(duration_seconds) if duration_seconds is not None else None,
        "elapsed_seconds": None,
        "winners": winners,
        "outcome": outcome,
        "experiment_id": None,
        "experiment_game_index": None,
        "projects": [],
        "teams": teams,
        "sides": demo.get("sides", []),
        "has_stats": bool(demo.get("has_stats")),
        "timeline_source": "demo_sdfz" if demo.get("has_stats") else "none",
        "ai_script_errors": 0,
        "ai_script_warnings": 0,
    }


def _participant_tokens(entry: dict) -> list[str]:
    tokens: list[str] = []
    for side in entry.get("sides", []):
        for p in side.get("players", []):
            if p:
                tokens.append(str(p))
        for b in side.get("bots", []):
            if b:
                tokens.append(str(b))
        for bd in side.get("bot_details", []):
            if not isinstance(bd, dict):
                continue
            for val in (bd.get("name"), bd.get("short_name"), bd.get("profile")):
                if val:
                    tokens.append(str(val))
            if bd.get("short_name") and bd.get("profile"):
                tokens.append(f"{bd['short_name']}:{bd['profile']}")
            if bd.get("name") and bd.get("profile"):
                tokens.append(f"{bd['name']}:{bd['profile']}")
    for proj in entry.get("projects", []):
        if proj:
            tokens.append(str(proj))
    return tokens


def _side_matches_focus(side: dict, focus: str) -> bool:
    needle = focus.casefold().strip()
    if not needle:
        return False
    candidates: list[str] = []
    candidates.extend(str(p) for p in side.get("players", []) if p)
    candidates.extend(str(b) for b in side.get("bots", []) if b)
    for bd in side.get("bot_details", []):
        if not isinstance(bd, dict):
            continue
        for val in (bd.get("name"), bd.get("short_name"), bd.get("profile")):
            if val:
                candidates.append(str(val))
        if bd.get("short_name") and bd.get("profile"):
            candidates.append(f"{bd['short_name']}:{bd['profile']}")
        if bd.get("name") and bd.get("profile"):
            candidates.append(f"{bd['name']}:{bd['profile']}")
    for cand in candidates:
        low = cand.casefold()
        if low == needle or needle in low:
            return True
    return False


def _entry_matches_filters(
    entry: dict,
    *,
    query: str = "",
    mode: str = "",
    map_name: str = "",
    project: str | None = None,
    profile: str | None = None,
    faction: str | None = None,
    has_demo_only: bool = False,
    min_seconds: float | None = None,
    max_seconds: float | None = None,
) -> bool:
    if mode and entry.get("mode") != mode:
        return False
    if has_demo_only and not entry.get("has_demo"):
        return False
    if map_name and map_name.casefold().strip() not in str(entry.get("map", "")).casefold():
        return False
    dur = entry.get("duration_seconds")
    if min_seconds is not None and (dur is None or dur < min_seconds):
        return False
    if max_seconds is not None and (dur is None or dur > max_seconds):
        return False
    if project:
        target = project.casefold().strip()
        proj_match = any(str(p).casefold() == target for p in entry.get("projects", []))
        bot_match = any(
            str(bd.get("short_name", "")).casefold() == target
            for side in entry.get("sides", [])
            for bd in side.get("bot_details", [])
            if isinstance(bd, dict)
        )
        if not (proj_match or bot_match):
            return False
    if profile:
        target = profile.casefold().strip()
        if not any(
            str(bd.get("profile", "")).casefold() == target
            for side in entry.get("sides", [])
            for bd in side.get("bot_details", [])
            if isinstance(bd, dict)
        ):
            return False
    if faction:
        target = faction.casefold().strip()
        team_match = any(str(t.get("faction", "")).casefold() == target for t in entry.get("teams", []))
        side_match = any(
            str(fac).casefold() == target
            for side in entry.get("sides", [])
            for fac in side.get("factions", [])
        )
        if not (team_match or side_match):
            return False
    if query:
        terms = query.casefold().split()
        haystack = " ".join([str(entry.get("map", "")), str(entry.get("id", "")), *_participant_tokens(entry)]).casefold()
        if not all(term in haystack for term in terms):
            return False
    return True


def _compact_listing_item(entry: dict) -> dict:
    sides_out = []
    for side in entry.get("sides", []):
        sides_out.append({
            "ally_team": side.get("ally_team"),
            "players": side.get("players", []),
            "bots": side.get("bots", []),
            "profiles": [bd.get("profile") for bd in side.get("bot_details", []) if isinstance(bd, dict) and bd.get("profile")],
        })
    return {
        "ref_type": entry["ref_type"],
        "id": entry["id"],
        "run_id": entry.get("run_id"),
        "replay_file": entry.get("replay_file"),
        "has_demo": entry.get("has_demo", False),
        "timestamp": entry.get("timestamp"),
        "map": entry.get("map"),
        "game": entry.get("game"),
        "mode": entry.get("mode"),
        "duration_seconds": _round(entry.get("duration_seconds"), 1),
        "outcome": entry.get("outcome"),
        "has_stats": entry.get("has_stats", False),
        "experiment_id": entry.get("experiment_id"),
        "projects": entry.get("projects", []),
        "sides": sides_out,
    }


def _scan_studio_matches(repo_root: Path, *, include_smoke: bool = False) -> list[dict]:
    matches_dir = repo_root / "data" / "studio-matches" / "matches"
    try:
        installation._check_links(repo_root, repo_root / "data")
        installation._check_links(repo_root, repo_root / "data" / "studio-matches")
        installation._check_links(repo_root, matches_dir)
    except installation.InstallationError:
        return []
    if not matches_dir.is_dir():
        return []
    history = _history_index(repo_root)
    items: list[dict] = []
    resolved_matches = matches_dir.resolve()
    for child in matches_dir.iterdir():
        if not child.name.startswith("match-") and not (include_smoke and child.name.startswith("smoke-")):
            continue
        if not _RUN_ID_RE.fullmatch(child.name):
            continue
        try:
            installation._check_links(matches_dir, child)
            if not child.is_dir() or not child.resolve().is_relative_to(resolved_matches):
                continue
        except (OSError, installation.InstallationError):
            continue
        entry = _normalize_studio_match(repo_root, child.name, need_series=False, history_entry=history.get(child.name))
        if entry is not None:
            items.append(entry)
    return items


def _scan_demo_replays(bar_root: Path | None) -> tuple[list[dict], str, int]:
    if bar_root is None:
        return [], "unconfigured", 0
    history = studio_replays.ReplayHistory()
    games, found, skipped = history.scan_all(bar_root)
    if not found:
        return [], "missing", 0
    items: list[dict] = []
    for game in games:
        filename = game.get("filename")
        if not filename:
            continue
        winners = game.get("winners")
        ts_epoch = float(game.get("timestamp") or 0)
        items.append({
            "ref_type": "replay",
            "id": filename,
            "run_id": None,
            "replay_file": filename,
            "has_demo": True,
            "map": game.get("map", ""),
            "game": game.get("game", ""),
            "engine": game.get("engine", ""),
            "timestamp": _iso_from_epoch(ts_epoch),
            "timestamp_epoch": ts_epoch,
            "mode": game.get("mode", ""),
            "duration_seconds": float(game["game_seconds"]) if game.get("game_seconds") is not None else None,
            "elapsed_seconds": None,
            "winners": winners,
            "outcome": "unknown",
            "experiment_id": None,
            "experiment_game_index": None,
            "projects": [],
            "teams": [],
            "sides": game.get("sides", []),
            "has_stats": bool(game.get("has_stats")),
            "timeline_source": "demo_sdfz" if game.get("has_stats") else "none",
            "ai_script_errors": 0,
            "ai_script_warnings": 0,
        })
    return items, "ready", skipped


def list_replays(
    repo_root: str | Path,
    bar_root: str | Path | None = None,
    *,
    source: str = "both",
    offset: int = 0,
    limit: int = 50,
    query: str = "",
    mode: str = "",
    map_name: str = "",
    project: str | None = None,
    profile: str | None = None,
    has_demo_only: bool = False,
) -> dict[str, Any]:
    """List local .sdfz replays and/or Studio headless matches with unified filtering and paging."""
    if source not in _VALID_SOURCES:
        raise ValueError("source must be 'replays', 'matches', or 'both'.")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("offset must be >= 0 and limit must be between 1 and 100.")
    if mode not in _VALID_MODES:
        raise ValueError("mode must be '', 'pvp', 'vs-ai', or 'ai-vs-ai'.")
    if len(query) > 256:
        raise ValueError("query must be at most 256 characters.")

    repo = Path(repo_root).expanduser().resolve()
    resolved_bar = resolve_bar_root(repo, bar_root)
    combined: list[dict] = []
    sources_info: dict[str, Any] = {}

    if source in {"matches", "both"}:
        match_items = _scan_studio_matches(repo)
        combined.extend(match_items)
        sources_info["matches"] = {"count": len(match_items)}
    if source in {"replays", "both"}:
        replay_items, replay_status, skipped = _scan_demo_replays(resolved_bar)
        combined.extend(replay_items)
        sources_info["replays"] = {"status": replay_status, "count": len(replay_items), "skipped": skipped}

    filtered = [
        item for item in combined
        if _entry_matches_filters(
            item,
            query=query, mode=mode, map_name=map_name, project=project, profile=profile,
            has_demo_only=has_demo_only,
        )
    ]
    filtered.sort(key=lambda item: (item.get("timestamp_epoch") or 0.0, str(item.get("id", ""))), reverse=True)
    page = [_compact_listing_item(item) for item in filtered[offset:offset + limit]]
    return {
        "items": page,
        "total": len(filtered),
        "next_offset": offset + limit if offset + limit < len(filtered) else None,
        "sources": sources_info,
    }


def _aggregate_side_series(entry: dict) -> dict[int, list[dict]]:
    """Combine per-team stat series into per-ally_team sorted series."""
    by_side_frames: dict[int, dict[float, dict[str, float]]] = {}
    for team in entry.get("teams", []):
        ally = team.get("ally_team")
        if type(ally) is not int:
            continue
        series = team.get("series")
        if not series:
            continue
        side_frames = by_side_frames.setdefault(ally, {})
        for sample in series:
            sec = round(float(sample["seconds"]), 2)
            stats = sample.get("stats") or {}
            bucket = side_frames.setdefault(sec, {key: 0.0 for key in _STAT_KEYS})
            for key in _STAT_KEYS:
                val = stats.get(key)
                if isinstance(val, (int, float)) and math.isfinite(val):
                    bucket[key] += float(val)
    result: dict[int, list[dict]] = {}
    for ally, frames in by_side_frames.items():
        result[ally] = [{"seconds": sec, "stats": frames[sec]} for sec in sorted(frames)]
    return result


def _sample_at_time(series: list[dict], target_seconds: float) -> dict | None:
    if not series:
        return None
    best = None
    for sample in series:
        if sample["seconds"] <= target_seconds + 0.01:
            best = sample
        else:
            break
    if best is None:
        best = series[0]
    return best


def _derived_side_metrics(stats: dict[str, float], prev_stats: dict[str, float] | None, dt: float) -> dict[str, Any]:
    mp = stats.get("metal_produced", 0.0)
    ep = stats.get("energy_produced", 0.0)
    mu = stats.get("metal_used", 0.0)
    eu = stats.get("energy_used", 0.0)
    mx = stats.get("metal_excess", 0.0)
    ex = stats.get("energy_excess", 0.0)
    dd = stats.get("damage_dealt", 0.0)
    dr = stats.get("damage_received", 0.0)
    up = stats.get("units_produced", 0.0)
    uk = stats.get("units_killed", 0.0)
    ud = stats.get("units_died", 0.0)

    prev = prev_stats or {}
    d_mp = max(0.0, mp - prev.get("metal_produced", 0.0))
    d_ep = max(0.0, ep - prev.get("energy_produced", 0.0))
    d_dd = max(0.0, dd - prev.get("damage_dealt", 0.0))
    d_mx = max(0.0, mx - prev.get("metal_excess", 0.0))
    d_ex = max(0.0, ex - prev.get("energy_excess", 0.0))
    d_up = max(0.0, up - prev.get("units_produced", 0.0))
    d_uk = max(0.0, uk - prev.get("units_killed", 0.0))
    d_ud = max(0.0, ud - prev.get("units_died", 0.0))

    effective_eco = mp + ep / 60.0
    out: dict[str, Any] = {
        "metal_produced": round(mp, 1),
        "energy_produced": round(ep, 1),
        "effective_eco": round(effective_eco, 1),
        "metal_used": round(mu, 1),
        "energy_used": round(eu, 1),
        "metal_excess": round(mx, 1),
        "energy_excess": round(ex, 1),
        "damage_dealt": round(dd, 1),
        "damage_received": round(dr, 1),
        "units_produced": int(round(up)),
        "units_killed": int(round(uk)),
        "units_died": int(round(ud)),
        "metal_spend_ratio": _ratio(mu, mp),
        "metal_excess_pct": _pct(mx, mp),
        "energy_excess_pct": _pct(ex, ep),
        "damage_efficiency": _ratio(dd, dr),
        "unit_kd": _ratio(uk, ud),
    }
    if dt > 0:
        out.update({
            "metal_per_s": round(d_mp / dt, 2),
            "energy_per_s": round(d_ep / dt, 1),
            "damage_per_s": round(d_dd / dt, 1),
            "metal_excess_delta": round(d_mx, 1),
            "energy_excess_delta": round(d_ex, 1),
            "metal_produced_delta": round(d_mp, 1),
            "energy_produced_delta": round(d_ep, 1),
            "damage_dealt_delta": round(d_dd, 1),
            "units_produced_delta": int(round(d_up)),
            "units_killed_delta": int(round(d_uk)),
            "units_died_delta": int(round(d_ud)),
        })
    return out


def _detect_turning_points(buckets: list[dict]) -> list[dict]:
    events: list[dict] = []
    if len(buckets) < 2:
        return events

    prev_metal_sign = 0
    prev_dmg_sign = 0
    combat_candidates: list[tuple[float, float, dict]] = []
    prev_metal_rates: dict[int, float] = {}

    for index, bucket in enumerate(buckets):
        sec = bucket["seconds"]
        sides = bucket["sides"]
        if len(sides) == 2 and sec >= 60:
            lead = bucket.get("lead_side1_minus_side2") or {}
            m_lead = lead.get("metal_produced", 0.0)
            if abs(m_lead) >= 150:
                sign = 1 if m_lead > 0 else -1
                if prev_metal_sign and sign != prev_metal_sign:
                    events.append({
                        "seconds": sec,
                        "type": "metal_lead_change",
                        "leader_side": 1 if sign > 0 else 2,
                        "detail": f"Side {1 if sign > 0 else 2} took metal production lead ({m_lead:+.0f})",
                    })
                prev_metal_sign = sign
            d_lead = lead.get("damage_dealt", 0.0)
            if abs(d_lead) >= 500:
                sign = 1 if d_lead > 0 else -1
                if prev_dmg_sign and sign != prev_dmg_sign:
                    events.append({
                        "seconds": sec,
                        "type": "damage_lead_change",
                        "leader_side": 1 if sign > 0 else 2,
                        "detail": f"Side {1 if sign > 0 else 2} took cumulative damage lead ({d_lead:+.0f})",
                    })
                prev_dmg_sign = sign

        total_dmg_delta = 0.0
        for side_entry in sides:
            ally = side_entry["ally_team"]
            m_rate = side_entry.get("metal_per_s")
            if m_rate is not None:
                prev_rate = prev_metal_rates.get(ally)
                if index > 0 and prev_rate is not None and prev_rate >= 10.0 and m_rate <= prev_rate * 0.65:
                    events.append({
                        "seconds": sec,
                        "type": "eco_stall",
                        "side": ally + 1,
                        "detail": f"Side {ally + 1} metal income dropped {prev_rate:.1f} -> {m_rate:.1f}/s",
                    })
                prev_metal_rates[ally] = m_rate

            mx_delta = side_entry.get("metal_excess_delta", 0.0)
            mp_delta = side_entry.get("metal_produced_delta", 0.0)
            ex_delta = side_entry.get("energy_excess_delta", 0.0)
            ep_delta = side_entry.get("energy_produced_delta", 0.0)
            if mp_delta > 0 and mx_delta >= 100 and (mx_delta / mp_delta) > 0.20:
                events.append({
                    "seconds": sec,
                    "type": "excess_spike",
                    "side": ally + 1,
                    "resource": "metal",
                    "detail": f"Side {ally + 1} wasted {mx_delta:.0f} metal ({100 * mx_delta / mp_delta:.0f}% of interval output)",
                })
            elif ep_delta > 0 and ex_delta >= 5000 and (ex_delta / ep_delta) > 0.25:
                events.append({
                    "seconds": sec,
                    "type": "excess_spike",
                    "side": ally + 1,
                    "resource": "energy",
                    "detail": f"Side {ally + 1} wasted {ex_delta:.0f} energy ({100 * ex_delta / ep_delta:.0f}% of interval output)",
                })

            total_dmg_delta += float(side_entry.get("damage_dealt_delta") or 0.0)

        if index > 0 and total_dmg_delta > 0:
            combat_candidates.append((total_dmg_delta, sec, bucket))

    if combat_candidates:
        avg_dmg = sum(item[0] for item in combat_candidates) / len(combat_candidates)
        top_spikes = sorted(combat_candidates, key=lambda item: item[0], reverse=True)[:3]
        for dmg, sec, bucket in top_spikes:
            if dmg >= max(500.0, avg_dmg * 1.4):
                per_side = ", ".join(
                    f"S{s['ally_team'] + 1} dealt {s.get('damage_dealt_delta', 0):.0f}"
                    for s in bucket["sides"]
                )
                events.append({
                    "seconds": sec,
                    "type": "combat_spike",
                    "detail": f"Major engagement ({per_side})",
                })

    events.sort(key=lambda ev: ev["seconds"])
    return events[:12]


def analyze_timeline(
    repo_root: str | Path,
    bar_root: str | Path | None = None,
    *,
    run_id: str | None = None,
    replay_file: str | None = None,
    interval_seconds: int = 60,
    include_diagnostics: bool = True,
) -> dict[str, Any]:
    """Analyze a single Studio match or .sdfz replay into time-bucketed metrics and turning points."""
    if bool(run_id) == bool(replay_file):
        raise ValueError("Provide exactly one of run_id or replay_file.")
    if type(interval_seconds) is not int or not 15 <= interval_seconds <= 600:
        raise ValueError("interval_seconds must be an integer between 15 and 600.")

    repo = Path(repo_root).expanduser().resolve()
    if run_id is not None:
        entry = _normalize_studio_match(repo, run_id, need_series=True, include_diagnostics=include_diagnostics)
        if entry is None:
            raise ValueError(f"Match {run_id!r} was not found or has no readable result.json.")
    else:
        resolved_bar = resolve_bar_root(repo, bar_root)
        if resolved_bar is None:
            raise ValueError("BAR installation root is not configured or could not be found.")
        entry = _normalize_demo_replay(resolved_bar, replay_file or "", need_series=True)
        if entry is None:
            raise ValueError(f"Replay {replay_file!r} was not found or could not be parsed.")

    side_series = _aggregate_side_series(entry)
    ally_teams = sorted({side["ally_team"] for side in entry.get("sides", []) if type(side.get("ally_team")) is int})

    # Fallback final summary from teams[*].stats when series isn't available.
    max_time = entry.get("duration_seconds") or 0.0
    for seq in side_series.values():
        if seq:
            max_time = max(max_time, seq[-1]["seconds"])

    buckets: list[dict] = []
    if side_series and max_time > 0:
        targets: list[float] = []
        t = float(interval_seconds)
        while t < max_time - 1.0:
            targets.append(t)
            t += interval_seconds
        targets.append(round(max_time, 1))

        prev_by_side: dict[int, dict[str, float]] = {}
        prev_sec = 0.0
        for target in targets:
            dt = max(0.0, target - prev_sec)
            bucket_sides = []
            for ally in ally_teams:
                sample = _sample_at_time(side_series.get(ally, []), target)
                stats = sample["stats"] if sample else {k: 0.0 for k in _STAT_KEYS}
                metrics = _derived_side_metrics(stats, prev_by_side.get(ally), dt)
                prev_by_side[ally] = dict(stats)
                bucket_sides.append({"ally_team": ally, "side": ally + 1, **metrics})
            bucket: dict[str, Any] = {"seconds": round(target, 1), "sides": bucket_sides}
            if len(bucket_sides) == 2:
                s1, s2 = bucket_sides[0], bucket_sides[1]
                bucket["lead_side1_minus_side2"] = {
                    "metal_produced": round(s1["metal_produced"] - s2["metal_produced"], 1),
                    "effective_eco": round(s1["effective_eco"] - s2["effective_eco"], 1),
                    "damage_dealt": round(s1["damage_dealt"] - s2["damage_dealt"], 1),
                    "units_killed_net": s1["units_killed"] - s2["units_killed"],
                }
            buckets.append(bucket)
            prev_sec = target

    # Build final_summary directly from side_series ends or team stats.
    final_summary: list[dict] = []
    for ally in ally_teams:
        seq = side_series.get(ally, [])
        if seq:
            final_stats = seq[-1]["stats"]
        else:
            final_stats = {k: 0.0 for k in _STAT_KEYS}
            for team in entry.get("teams", []):
                if team.get("ally_team") == ally and isinstance(team.get("stats"), dict):
                    for k in _STAT_KEYS:
                        val = team["stats"].get(k)
                        if isinstance(val, (int, float)) and math.isfinite(val):
                            final_stats[k] += float(val)
        side_info = next((s for s in entry.get("sides", []) if s.get("ally_team") == ally), {})
        final_summary.append({
            "ally_team": ally,
            "side": ally + 1,
            "players": side_info.get("players", []),
            "bots": side_info.get("bots", []),
            "bot_details": side_info.get("bot_details", []),
            **_derived_side_metrics(final_stats, None, 0.0),
        })

    turning_points = _detect_turning_points(buckets)
    result: dict[str, Any] = {
        "match": _compact_listing_item(entry),
        "timeline_source": entry.get("timeline_source", "none"),
        "interval_seconds": interval_seconds,
        "final_summary": final_summary,
        "buckets": buckets,
        "turning_points": turning_points,
    }
    if "diagnostics" in entry:
        result["diagnostics"] = entry["diagnostics"]
    return result


def _experiment_run_ids(repo_root: Path, experiment_id: str) -> tuple[list[str], dict]:
    exp_id = _validate_experiment_id(experiment_id)
    exp_data = _read_json_artifact(
        repo_root, "data", "studio-matches", "experiments", exp_id, "experiment.json",
        max_bytes=_MAX_EXPERIMENT_BYTES,
    )
    if exp_data is None:
        raise ValueError(f"Experiment {exp_id!r} was not found or could not be read.")
    experiment = exp_data.get("experiment") if isinstance(exp_data.get("experiment"), dict) else exp_data
    run_ids: list[str] = []
    seen: set[str] = set()
    for game in experiment.get("games", []):
        if not isinstance(game, dict):
            continue
        rid = game.get("run_id") or (game.get("logs") or {}).get("run_id")
        if isinstance(rid, str) and _RUN_ID_RE.fullmatch(rid) and rid not in seen:
            seen.add(rid)
            run_ids.append(rid)
    if not run_ids:
        for item in _scan_studio_matches(repo_root):
            if item.get("experiment_id") == exp_id and item["id"] not in seen:
                seen.add(item["id"])
                run_ids.append(item["id"])
    return run_ids, experiment


def _stat_distribution(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"p25": None, "median": None, "p75": None}
    return {
        "p25": _percentile(values, 0.25),
        "median": round(float(statistics.median(values)), 2),
        "p75": _percentile(values, 0.75),
    }


def _side_label(side: dict) -> str:
    names: list[str] = []
    names.extend(str(p) for p in side.get("players", []) if p)
    for bd in side.get("bot_details", []):
        if isinstance(bd, dict):
            base = bd.get("short_name") or bd.get("name") or "AI"
            prof = bd.get("profile")
            names.append(f"{base}:{prof}" if prof else str(base))
    if not names:
        names.extend(str(b) for b in side.get("bots", []) if b)
    return " + ".join(names) if names else f"Side {side.get('ally_team', 0) + 1}"


def summarize_replays(
    repo_root: str | Path,
    bar_root: str | Path | None = None,
    *,
    source: str = "both",
    experiment_id: str | None = None,
    run_ids: list[str] | None = None,
    replay_files: list[str] | None = None,
    project: str | None = None,
    profile: str | None = None,
    map_name: str | None = None,
    query: str = "",
    mode: str = "",
    faction: str | None = None,
    focus: str | None = None,
    min_seconds: float | None = None,
    max_seconds: float | None = None,
    checkpoints: list[int] | tuple[int, ...] = (120, 300, 600, 900, 1200, 1800),
    limit: int = 100,
) -> dict[str, Any]:
    """Aggregate outcomes, economy/damage checkpoints, win/loss divergence, and outliers across matches."""
    if source not in _VALID_SOURCES:
        raise ValueError("source must be 'replays', 'matches', or 'both'.")
    if mode not in _VALID_MODES:
        raise ValueError("mode must be '', 'pvp', 'vs-ai', or 'ai-vs-ai'.")
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("limit must be an integer between 1 and 200.")
    if not checkpoints or len(checkpoints) > 12 or any(type(c) is not int or c <= 0 for c in checkpoints):
        raise ValueError("checkpoints must contain 1 to 12 positive integers (seconds).")
    checkpoint_list = sorted(set(checkpoints))

    repo = Path(repo_root).expanduser().resolve()
    resolved_bar = resolve_bar_root(repo, bar_root)
    history = _history_index(repo)

    entries: list[dict] = []
    if experiment_id:
        exp_runs, _ = _experiment_run_ids(repo, experiment_id)
        for rid in exp_runs[:limit]:
            entry = _normalize_studio_match(repo, rid, need_series=True, history_entry=history.get(rid))
            if entry is not None:
                entries.append(entry)
    elif run_ids is not None or replay_files is not None:
        for rid in (run_ids or []):
            if len(entries) >= limit:
                break
            entry = _normalize_studio_match(repo, rid, need_series=True, history_entry=history.get(rid))
            if entry is not None:
                entries.append(entry)
        for fname in (replay_files or []):
            if len(entries) >= limit:
                break
            if resolved_bar is None:
                raise ValueError("BAR installation root is not configured for replay_files.")
            entry = _normalize_demo_replay(resolved_bar, fname, need_series=True)
            if entry is not None:
                entries.append(entry)
    else:
        candidates: list[dict] = []
        if source in {"matches", "both"}:
            candidates.extend(_scan_studio_matches(repo))
        if source in {"replays", "both"}:
            replay_items, _, _ = _scan_demo_replays(resolved_bar)
            candidates.extend(replay_items)
        candidates.sort(key=lambda item: (item.get("timestamp_epoch") or 0.0, str(item.get("id", ""))), reverse=True)
        matched_candidates = [
            item for item in candidates
            if _entry_matches_filters(
                item,
                query=query, mode=mode, map_name=map_name or "", project=project,
                profile=profile, faction=faction, min_seconds=min_seconds, max_seconds=max_seconds,
            )
        ]
        for item in matched_candidates[:limit]:
            if item["ref_type"] == "match":
                loaded = _normalize_studio_match(repo, item["id"], need_series=True, history_entry=history.get(item["id"]))
            else:
                loaded = _normalize_demo_replay(resolved_bar, item["id"], need_series=True) if resolved_bar else None
            if loaded is not None:
                entries.append(loaded)

    # Apply final filters (handles experiment_id / explicit lists with extra filters cleanly).
    entries = [
        e for e in entries
        if _entry_matches_filters(
            e,
            query=query, mode=mode, map_name=map_name or "", project=project,
            profile=profile, faction=faction, min_seconds=min_seconds, max_seconds=max_seconds,
        )
    ]

    counts = {
        "analyzed": len(entries),
        "with_stats": sum(1 for e in entries if e.get("has_stats")),
        "decided": sum(1 for e in entries if e.get("outcome") in {"side1", "side2"}),
        "draws": sum(1 for e in entries if e.get("outcome") == "draw"),
        "timeouts": sum(1 for e in entries if e.get("outcome") == "timeout"),
        "failed_or_unknown": sum(1 for e in entries if e.get("outcome") not in {"side1", "side2", "draw", "timeout"}),
    }

    durations = [float(e["duration_seconds"]) for e in entries if isinstance(e.get("duration_seconds"), (int, float))]
    duration_summary = {
        "min": round(min(durations), 1) if durations else None,
        "median": round(float(statistics.median(durations)), 1) if durations else None,
        "p75": _percentile(durations, 0.75),
        "max": round(max(durations), 1) if durations else None,
    }

    by_map: dict[str, dict] = {}
    by_faction: dict[str, dict] = {}
    by_matchup: dict[str, dict] = {}
    side_stats = {"side1_wins": 0, "side2_wins": 0, "draws": 0, "decided": 0}

    focus_tally = {"present": 0, "wins": 0, "losses": 0, "draws": 0, "undecided": 0}

    # Checkpoint buckets: cp -> metric lists
    cp_all: dict[int, dict[str, list[float]]] = {cp: {m: [] for m in ("metal_produced", "energy_produced", "effective_eco", "damage_dealt", "units_killed", "units_died")} for cp in checkpoint_list}
    cp_focus: dict[int, dict[str, list[float]]] = {cp: {m: [] for m in ("focus_metal", "opp_metal", "delta_metal", "focus_eco", "opp_eco", "delta_eco", "focus_dmg", "opp_dmg", "delta_dmg")} for cp in checkpoint_list}
    cp_win_loss: dict[str, dict[int, dict[str, list[float]]]] = {
        "wins": {cp: {m: [] for m in ("delta_metal", "delta_eco", "delta_dmg", "focus_dmg_eff")} for cp in checkpoint_list},
        "losses": {cp: {m: [] for m in ("delta_metal", "delta_eco", "delta_dmg", "focus_dmg_eff")} for cp in checkpoint_list},
    }

    fastest_decided: list[dict] = []
    fastest_focus_losses: list[dict] = []
    eco_upsets: list[dict] = []
    high_excess: list[dict] = []
    script_error_runs: list[dict] = []

    for entry in entries:
        m_name = entry.get("map") or "Unknown"
        m_bucket = by_map.setdefault(m_name, {"games": 0, "decided": 0, "side1_wins": 0, "side2_wins": 0, "draws": 0, "focus_wins": 0, "focus_losses": 0})
        m_bucket["games"] += 1

        outcome = entry.get("outcome")
        if outcome == "side1":
            side_stats["side1_wins"] += 1
            side_stats["decided"] += 1
            m_bucket["decided"] += 1
            m_bucket["side1_wins"] += 1
        elif outcome == "side2":
            side_stats["side2_wins"] += 1
            side_stats["decided"] += 1
            m_bucket["decided"] += 1
            m_bucket["side2_wins"] += 1
        elif outcome == "draw":
            side_stats["draws"] += 1
            m_bucket["draws"] += 1

        sides = entry.get("sides", [])
        if len(sides) == 2:
            s1_lbl = _side_label(sides[0])
            s2_lbl = _side_label(sides[1])
            pair_key = " vs ".join(sorted([s1_lbl, s2_lbl]))
            mb = by_matchup.setdefault(pair_key, {"games": 0, "decided": 0, "draws": 0, "timeouts": 0})
            mb["games"] += 1
            if outcome in {"side1", "side2"}:
                mb["decided"] += 1
            elif outcome == "draw":
                mb["draws"] += 1
            elif outcome == "timeout":
                mb["timeouts"] += 1

        # Faction breakdown from teams
        winners_set = set(entry.get("winners") or [])
        seen_side_factions: set[tuple[int, str]] = set()
        for team in entry.get("teams", []):
            fac = team.get("faction") or ""
            ally = team.get("ally_team")
            if not fac or type(ally) is not int or (ally, fac) in seen_side_factions:
                continue
            seen_side_factions.add((ally, fac))
            fb = by_faction.setdefault(fac, {"sides": 0, "wins": 0, "losses": 0, "draws": 0})
            fb["sides"] += 1
            if outcome in {"side1", "side2"}:
                if ally in winners_set:
                    fb["wins"] += 1
                else:
                    fb["losses"] += 1
            elif outcome == "draw":
                fb["draws"] += 1

        # Focus classification
        focus_ally: int | None = None
        focus_result: str | None = None
        if focus:
            matching_allies = [s["ally_team"] for s in sides if _side_matches_focus(s, focus)]
            if len(matching_allies) == 1:
                focus_ally = matching_allies[0]
                focus_tally["present"] += 1
                if outcome in {"side1", "side2"}:
                    if focus_ally in winners_set:
                        focus_tally["wins"] += 1
                        focus_result = "win"
                        m_bucket["focus_wins"] += 1
                    else:
                        focus_tally["losses"] += 1
                        focus_result = "loss"
                        m_bucket["focus_losses"] += 1
                elif outcome == "draw":
                    focus_tally["draws"] += 1
                    focus_result = "draw"
                else:
                    focus_tally["undecided"] += 1
                    focus_result = "undecided"

        # Outlier collection
        dur = entry.get("duration_seconds")
        base_outlier = {
            "ref_type": entry["ref_type"],
            "id": entry["id"],
            "map": m_name,
            "duration_seconds": _round(dur, 1),
            "outcome": outcome,
        }
        if outcome in {"side1", "side2"} and isinstance(dur, (int, float)):
            fastest_decided.append({**base_outlier, "detail": f"Decided in {dur:.0f}s ({outcome})"})
            if focus_result == "loss":
                fastest_focus_losses.append({**base_outlier, "detail": f"{focus} lost in {dur:.0f}s"})

        if entry.get("ai_script_errors", 0) > 0 or entry.get("ai_script_warnings", 0) > 0:
            script_error_runs.append({
                **base_outlier,
                "ai_script_errors": entry["ai_script_errors"],
                "ai_script_warnings": entry["ai_script_warnings"],
                "detail": f"{entry['ai_script_errors']} errors, {entry['ai_script_warnings']} warnings",
            })

        side_series = _aggregate_side_series(entry)
        # Final totals per side for eco upset / excess outliers
        final_by_side: dict[int, dict[str, float]] = {}
        for s in sides:
            ally = s.get("ally_team")
            if type(ally) is not int:
                continue
            seq = side_series.get(ally, [])
            if seq:
                final_by_side[ally] = seq[-1]["stats"]
            else:
                totals = {k: 0.0 for k in _STAT_KEYS}
                has_any = False
                for t in entry.get("teams", []):
                    if t.get("ally_team") == ally and isinstance(t.get("stats"), dict):
                        for k in _STAT_KEYS:
                            v = t["stats"].get(k)
                            if isinstance(v, (int, float)) and math.isfinite(v):
                                totals[k] += float(v)
                                has_any = True
                if has_any:
                    final_by_side[ally] = totals

        if len(final_by_side) == 2 and outcome in {"side1", "side2"}:
            win_ally = 0 if outcome == "side1" else 1
            lose_ally = 1 - win_ally
            if win_ally in final_by_side and lose_ally in final_by_side:
                w_m = final_by_side[win_ally].get("metal_produced", 0.0)
                l_m = final_by_side[lose_ally].get("metal_produced", 0.0)
                if l_m > 0 and w_m < l_m * 0.9:
                    eco_upsets.append({
                        **base_outlier,
                        "deficit_metal": round(l_m - w_m, 1),
                        "detail": f"Winner produced {w_m:.0f} metal vs loser {l_m:.0f} ({w_m - l_m:+.0f})",
                    })

        for ally, fstats in final_by_side.items():
            mx_pct = _pct(fstats.get("metal_excess"), fstats.get("metal_produced"))
            ex_pct = _pct(fstats.get("energy_excess"), fstats.get("energy_produced"))
            if (mx_pct is not None and mx_pct >= 15.0) or (ex_pct is not None and ex_pct >= 25.0):
                high_excess.append({
                    **base_outlier,
                    "side": ally + 1,
                    "metal_excess_pct": mx_pct,
                    "energy_excess_pct": ex_pct,
                    "score": (mx_pct or 0.0) * 2.0 + (ex_pct or 0.0),
                    "detail": f"Side {ally + 1} excess: metal {mx_pct or 0:.1f}%, energy {ex_pct or 0:.1f}%",
                })

        # Checkpoint accumulation (only for matches that actually reached >= cp - 5s)
        for cp in checkpoint_list:
            if dur is not None and dur < cp - 5:
                continue
            sampled_sides: dict[int, dict[str, float]] = {}
            for ally, seq in side_series.items():
                if seq and seq[-1]["seconds"] >= cp - 5:
                    sample = _sample_at_time(seq, float(cp))
                    if sample:
                        sampled_sides[ally] = sample["stats"]
            if not sampled_sides:
                continue
            for stats in sampled_sides.values():
                mp = stats.get("metal_produced", 0.0)
                ep = stats.get("energy_produced", 0.0)
                cp_all[cp]["metal_produced"].append(mp)
                cp_all[cp]["energy_produced"].append(ep)
                cp_all[cp]["effective_eco"].append(mp + ep / 60.0)
                cp_all[cp]["damage_dealt"].append(stats.get("damage_dealt", 0.0))
                cp_all[cp]["units_killed"].append(stats.get("units_killed", 0.0))
                cp_all[cp]["units_died"].append(stats.get("units_died", 0.0))

            if focus_ally is not None and focus_ally in sampled_sides and len(sampled_sides) == 2:
                opp_ally = next(a for a in sampled_sides if a != focus_ally)
                fs = sampled_sides[focus_ally]
                os_ = sampled_sides[opp_ally]
                f_eco = fs.get("metal_produced", 0.0) + fs.get("energy_produced", 0.0) / 60.0
                o_eco = os_.get("metal_produced", 0.0) + os_.get("energy_produced", 0.0) / 60.0
                d_metal = fs.get("metal_produced", 0.0) - os_.get("metal_produced", 0.0)
                d_eco = f_eco - o_eco
                d_dmg = fs.get("damage_dealt", 0.0) - os_.get("damage_dealt", 0.0)
                cp_focus[cp]["focus_metal"].append(fs.get("metal_produced", 0.0))
                cp_focus[cp]["opp_metal"].append(os_.get("metal_produced", 0.0))
                cp_focus[cp]["delta_metal"].append(d_metal)
                cp_focus[cp]["focus_eco"].append(f_eco)
                cp_focus[cp]["opp_eco"].append(o_eco)
                cp_focus[cp]["delta_eco"].append(d_eco)
                cp_focus[cp]["focus_dmg"].append(fs.get("damage_dealt", 0.0))
                cp_focus[cp]["opp_dmg"].append(os_.get("damage_dealt", 0.0))
                cp_focus[cp]["delta_dmg"].append(d_dmg)
                if focus_result in {"win", "loss"}:
                    bucket_key = "wins" if focus_result == "win" else "losses"
                    cp_win_loss[bucket_key][cp]["delta_metal"].append(d_metal)
                    cp_win_loss[bucket_key][cp]["delta_eco"].append(d_eco)
                    cp_win_loss[bucket_key][cp]["delta_dmg"].append(d_dmg)
                    eff = _ratio(fs.get("damage_dealt", 0.0), fs.get("damage_received", 0.0))
                    if eff is not None:
                        cp_win_loss[bucket_key][cp]["focus_dmg_eff"].append(eff)

    checkpoint_curves: list[dict] = []
    for cp in checkpoint_list:
        n = len(cp_all[cp]["metal_produced"])
        if not n:
            continue
        row: dict[str, Any] = {
            "seconds": cp,
            "samples": n,
            "all_sides": {
                metric: _stat_distribution(cp_all[cp][metric])
                for metric in ("metal_produced", "energy_produced", "effective_eco", "damage_dealt", "units_killed", "units_died")
            },
        }
        if focus and cp_focus[cp]["delta_metal"]:
            row["focus_vs_opponent"] = {
                "matches": len(cp_focus[cp]["delta_metal"]),
                "focus_median_metal": round(float(statistics.median(cp_focus[cp]["focus_metal"])), 1),
                "opponent_median_metal": round(float(statistics.median(cp_focus[cp]["opp_metal"])), 1),
                "median_delta_metal": round(float(statistics.median(cp_focus[cp]["delta_metal"])), 1),
                "focus_median_effective_eco": round(float(statistics.median(cp_focus[cp]["focus_eco"])), 1),
                "opponent_median_effective_eco": round(float(statistics.median(cp_focus[cp]["opp_eco"])), 1),
                "median_delta_effective_eco": round(float(statistics.median(cp_focus[cp]["delta_eco"])), 1),
                "median_delta_damage": round(float(statistics.median(cp_focus[cp]["delta_dmg"])), 1),
            }
        checkpoint_curves.append(row)

    wins_vs_losses = None
    if focus and focus_tally["wins"] > 0 and focus_tally["losses"] > 0:
        wvl_rows = []
        for cp in checkpoint_list:
            w_bucket = cp_win_loss["wins"][cp]
            l_bucket = cp_win_loss["losses"][cp]
            if not w_bucket["delta_metal"] and not l_bucket["delta_metal"]:
                continue
            wvl_rows.append({
                "seconds": cp,
                "wins_n": len(w_bucket["delta_metal"]),
                "losses_n": len(l_bucket["delta_metal"]),
                "wins_median_delta_metal": round(float(statistics.median(w_bucket["delta_metal"])), 1) if w_bucket["delta_metal"] else None,
                "losses_median_delta_metal": round(float(statistics.median(l_bucket["delta_metal"])), 1) if l_bucket["delta_metal"] else None,
                "wins_median_delta_effective_eco": round(float(statistics.median(w_bucket["delta_eco"])), 1) if w_bucket["delta_eco"] else None,
                "losses_median_delta_effective_eco": round(float(statistics.median(l_bucket["delta_eco"])), 1) if l_bucket["delta_eco"] else None,
                "wins_median_delta_damage": round(float(statistics.median(w_bucket["delta_dmg"])), 1) if w_bucket["delta_dmg"] else None,
                "losses_median_delta_damage": round(float(statistics.median(l_bucket["delta_dmg"])), 1) if l_bucket["delta_dmg"] else None,
                "wins_median_damage_efficiency": round(float(statistics.median(w_bucket["focus_dmg_eff"])), 3) if w_bucket["focus_dmg_eff"] else None,
                "losses_median_damage_efficiency": round(float(statistics.median(l_bucket["focus_dmg_eff"])), 3) if l_bucket["focus_dmg_eff"] else None,
            })
        wins_vs_losses = wvl_rows

    fastest_decided.sort(key=lambda r: r["duration_seconds"] or 1e9)
    fastest_focus_losses.sort(key=lambda r: r["duration_seconds"] or 1e9)
    eco_upsets.sort(key=lambda r: r["deficit_metal"], reverse=True)
    high_excess.sort(key=lambda r: r["score"], reverse=True)
    for item in high_excess:
        item.pop("score", None)
    script_error_runs.sort(key=lambda r: (r["ai_script_errors"], r["ai_script_warnings"]), reverse=True)

    focus_summary = None
    if focus:
        decided_focus = focus_tally["wins"] + focus_tally["losses"]
        focus_summary = {
            "focus": focus,
            "matches_present": focus_tally["present"],
            "wins": focus_tally["wins"],
            "losses": focus_tally["losses"],
            "draws": focus_tally["draws"],
            "undecided": focus_tally["undecided"],
            "win_rate": _ratio(focus_tally["wins"], decided_focus, 4),
        }

    for fb in by_faction.values():
        decided_f = fb["wins"] + fb["losses"]
        fb["win_rate"] = _ratio(fb["wins"], decided_f, 4)

    top_matchups = [
        {"matchup": key, **val}
        for key, val in sorted(by_matchup.items(), key=lambda kv: kv[1]["games"], reverse=True)[:20]
    ]

    return {
        "counts": counts,
        "duration_seconds": duration_summary,
        "focus_summary": focus_summary,
        "by_side": {
            **side_stats,
            "side1_win_rate": _ratio(side_stats["side1_wins"], side_stats["decided"], 4),
            "side2_win_rate": _ratio(side_stats["side2_wins"], side_stats["decided"], 4),
        },
        "by_map": dict(sorted(by_map.items(), key=lambda kv: kv[1]["games"], reverse=True)),
        "by_faction": by_faction,
        "top_matchups": top_matchups,
        "checkpoint_curves": checkpoint_curves,
        "wins_vs_losses": wins_vs_losses,
        "outliers": {
            "fastest_decided": fastest_decided[:5],
            "fastest_focus_losses": fastest_focus_losses[:5],
            "eco_upsets": eco_upsets[:5],
            "high_excess": high_excess[:5],
            "script_error_runs": script_error_runs[:5],
        },
    }


_COHORT_KEYS = {
    "label", "source", "experiment_id", "run_ids", "replay_files", "project", "profile",
    "map_name", "query", "mode", "faction", "focus", "min_seconds", "max_seconds", "limit",
}


def _validate_cohort(cohort: dict, name: str) -> tuple[str, dict]:
    if not isinstance(cohort, dict):
        raise ValueError(f"{name} must be an object.")
    unknown = set(cohort) - _COHORT_KEYS
    if unknown:
        raise ValueError(f"Unsupported keys in {name}: {', '.join(sorted(unknown))}.")
    cleaned = dict(cohort)
    label = str(cleaned.pop("label", name) or name)
    return label, cleaned


def compare_cohorts(
    repo_root: str | Path,
    bar_root: str | Path | None = None,
    *,
    cohort_a: dict[str, Any],
    cohort_b: dict[str, Any],
    checkpoints: list[int] | tuple[int, ...] = (120, 300, 600, 900, 1200, 1800),
) -> dict[str, Any]:
    """Compare two replay/match cohorts (e.g., two AI profiles, patches, or experiments)."""
    label_a, filters_a = _validate_cohort(cohort_a, "cohort_a")
    label_b, filters_b = _validate_cohort(cohort_b, "cohort_b")

    summary_a = summarize_replays(repo_root, bar_root, checkpoints=checkpoints, **filters_a)
    summary_b = summarize_replays(repo_root, bar_root, checkpoints=checkpoints, **filters_b)

    def _win_rate(summary: dict) -> float | None:
        fs = summary.get("focus_summary")
        if fs is not None:
            return fs.get("win_rate")
        return summary.get("by_side", {}).get("side1_win_rate")

    wr_a = _win_rate(summary_a)
    wr_b = _win_rate(summary_b)
    dur_a = summary_a["duration_seconds"]["median"]
    dur_b = summary_b["duration_seconds"]["median"]

    cp_a = {row["seconds"]: row for row in summary_a["checkpoint_curves"]}
    cp_b = {row["seconds"]: row for row in summary_b["checkpoint_curves"]}
    checkpoint_deltas: list[dict] = []
    for sec in sorted(set(cp_a) & set(cp_b)):
        row_a, row_b = cp_a[sec], cp_b[sec]
        delta_row: dict[str, Any] = {"seconds": sec}
        for metric in ("metal_produced", "effective_eco", "damage_dealt"):
            va = row_a["all_sides"][metric]["median"]
            vb = row_b["all_sides"][metric]["median"]
            delta_row[f"{metric}_median_delta"] = round(vb - va, 2) if va is not None and vb is not None else None
        fva = row_a.get("focus_vs_opponent")
        fvb = row_b.get("focus_vs_opponent")
        if fva and fvb:
            delta_row["focus_delta_metal_change"] = round(fvb["median_delta_metal"] - fva["median_delta_metal"], 1)
            delta_row["focus_delta_eco_change"] = round(fvb["median_delta_effective_eco"] - fva["median_delta_effective_eco"], 1)
            delta_row["focus_delta_damage_change"] = round(fvb["median_delta_damage"] - fva["median_delta_damage"], 1)
        checkpoint_deltas.append(delta_row)

    shared_maps: dict[str, dict] = {}
    for m_name in sorted(set(summary_a["by_map"]) & set(summary_b["by_map"])):
        ma = summary_a["by_map"][m_name]
        mb = summary_b["by_map"][m_name]
        shared_maps[m_name] = {
            "cohort_a_games": ma["games"],
            "cohort_b_games": mb["games"],
            "cohort_a_focus_wins": ma["focus_wins"],
            "cohort_b_focus_wins": mb["focus_wins"],
        }

    return {
        "cohort_a": {"label": label_a, **summary_a},
        "cohort_b": {"label": label_b, **summary_b},
        "deltas_b_minus_a": {
            "win_rate_delta": round(wr_b - wr_a, 4) if wr_a is not None and wr_b is not None else None,
            "median_duration_delta_seconds": round(dur_b - dur_a, 1) if dur_a is not None and dur_b is not None else None,
            "checkpoint_deltas": checkpoint_deltas,
            "shared_maps": shared_maps,
        },
    }


def search_match_logs(
    repo_root: str | Path,
    *,
    run_ids: list[str] | None = None,
    experiment_id: str | None = None,
    project: str | None = None,
    profile: str | None = None,
    map_name: str | None = None,
    pattern: str | None = None,
    preset: str | None = None,
    ignore_case: bool = True,
    context_lines: int = 0,
    max_runs: int = 50,
    max_matches_per_run: int = 20,
    dedupe: bool = True,
) -> dict[str, Any]:
    """Search and deduplicate lines across multiple Studio match infolog.txt files."""
    if not pattern and not preset:
        raise ValueError("Provide a regex pattern, a preset, or both.")
    if preset is not None and preset not in _LOG_PRESETS:
        raise ValueError(f"preset must be one of: {', '.join(sorted(_LOG_PRESETS))}.")
    if pattern is not None:
        if not isinstance(pattern, str) or len(pattern) > _MAX_PATTERN_LEN:
            raise ValueError(f"pattern must be a string up to {_MAX_PATTERN_LEN} characters.")
        try:
            compiled = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as error:
            raise ValueError(f"Invalid regex pattern: {error}") from error
    else:
        compiled = _LOG_PRESETS[preset]  # type: ignore[index]

    if type(context_lines) is not int or not 0 <= context_lines <= 3:
        raise ValueError("context_lines must be an integer between 0 and 3.")
    if type(max_runs) is not int or not 1 <= max_runs <= 50:
        raise ValueError("max_runs must be an integer between 1 and 50.")
    if type(max_matches_per_run) is not int or not 1 <= max_matches_per_run <= 100:
        raise ValueError("max_matches_per_run must be an integer between 1 and 100.")

    repo = Path(repo_root).expanduser().resolve()
    target_runs: list[str] = []
    if run_ids:
        target_runs = [_validate_run_id(rid) for rid in run_ids][:max_runs]
    elif experiment_id:
        exp_runs, _ = _experiment_run_ids(repo, experiment_id)
        target_runs = exp_runs[:max_runs]
    else:
        matches = _scan_studio_matches(repo)
        matches.sort(key=lambda item: (item.get("timestamp_epoch") or 0.0, item["id"]), reverse=True)
        for item in matches:
            if _entry_matches_filters(item, map_name=map_name or "", project=project, profile=profile):
                target_runs.append(item["id"])
                if len(target_runs) >= max_runs:
                    break

    filter_noise = preset in {"ai_errors", "engine_errors"} and pattern is None
    groups: dict[str, dict[str, Any]] = {}
    per_run_hits: list[dict[str, Any]] = []
    runs_scanned = 0
    total_hits = 0

    for rid in target_runs:
        try:
            with headless.open_artifact(repo, "data", "studio-matches", "matches", rid, "infolog.txt") as stream:
                raw = stream.read(_MAX_LOG_BYTES + 1)
        except (FileNotFoundError, headless.MatchError, OSError):
            continue
        runs_scanned += 1
        if len(raw) > _MAX_LOG_BYTES:
            raw = raw[:_MAX_LOG_BYTES]
        lines = raw.decode("utf-8", errors="replace").splitlines()
        run_matches: list[dict[str, Any]] = []
        run_hit_count = 0
        for idx, line in enumerate(lines):
            if not compiled.search(line):
                continue
            stripped = _FRAMED_PREFIX_RE.sub("", line.strip())
            if filter_noise and _NOISY_ENGINE_RE.search(stripped):
                continue
            run_hit_count += 1
            total_hits += 1
            frame_match = _FRAME_ONLY_RE.match(line)
            frame = int(frame_match.group(1)) if frame_match else None
            if dedupe:
                group = groups.get(stripped)
                if group is None:
                    groups[stripped] = {
                        "message": stripped[:400],
                        "total_hits": 1,
                        "runs": {rid},
                        "sample_run_id": rid,
                        "sample_frame": frame,
                    }
                else:
                    group["total_hits"] += 1
                    group["runs"].add(rid)
            elif len(run_matches) < max_matches_per_run:
                entry: dict[str, Any] = {
                    "line_number": idx + 1,
                    "frame": frame,
                    "line": line.strip()[:500],
                }
                if context_lines:
                    start = max(0, idx - context_lines)
                    end = min(len(lines), idx + context_lines + 1)
                    entry["context"] = [l[:300] for l in lines[start:end]]
                run_matches.append(entry)
        if run_hit_count:
            item: dict[str, Any] = {"run_id": rid, "hit_count": run_hit_count}
            if not dedupe:
                item["matches"] = run_matches
            per_run_hits.append(item)

    result: dict[str, Any] = {
        "runs_requested": len(target_runs),
        "runs_scanned": runs_scanned,
        "runs_with_hits": len(per_run_hits),
        "total_hits": total_hits,
        "dedupe": dedupe,
    }
    if dedupe:
        grouped = [
            {
                "message": g["message"],
                "total_hits": g["total_hits"],
                "runs_affected": len(g["runs"]),
                "sample_run_id": g["sample_run_id"],
                "sample_frame": g["sample_frame"],
            }
            for g in sorted(groups.values(), key=lambda item: (item["runs"].__len__(), item["total_hits"]), reverse=True)[:100]
        ]
        result["grouped_matches"] = grouped
        result["per_run_counts"] = per_run_hits
    else:
        result["runs"] = per_run_hits
    return result


def _format_markdown(command: str, payload: dict[str, Any]) -> str:
    if command == "list":
        lines = [f"### Replays & Matches ({payload['total']} total)", ""]
        lines.append("| Type | ID | Map | Mode | Duration | Outcome | Stats |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for item in payload["items"]:
            dur = f"{item['duration_seconds']}s" if item.get("duration_seconds") is not None else "-"
            lines.append(
                f"| {item['ref_type']} | `{item['id']}` | {item.get('map') or '-'} | "
                f"{item.get('mode') or '-'} | {dur} | {item.get('outcome') or '-'} | {item.get('has_stats')} |"
            )
        return "\n".join(lines)

    if command == "timeline":
        match = payload["match"]
        lines = [
            f"### Timeline: `{match['id']}` ({match.get('map') or '-'}, {match.get('outcome')}, source={payload['timeline_source']})",
            "",
            "| Side | Players / Bots | Metal Prod | Metal Excess% | Damage Dealt | Dmg Eff | K/D |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for s in payload["final_summary"]:
            who = ", ".join(s.get("players") or s.get("bots") or [])
            lines.append(
                f"| Side {s['side']} | {who} | {s['metal_produced']} | {s.get('metal_excess_pct') or '-'} | "
                f"{s['damage_dealt']} | {s.get('damage_efficiency') or '-'} | {s.get('unit_kd') or '-'} |"
            )
        if payload["turning_points"]:
            lines.extend(["", "**Turning Points:**"])
            for tp in payload["turning_points"]:
                lines.append(f"- `{tp['seconds']}s` [{tp['type']}]: {tp['detail']}")
        return "\n".join(lines)

    if command == "summarize":
        c = payload["counts"]
        d = payload["duration_seconds"]
        lines = [
            f"### Cohort Summary ({c['analyzed']} games, {c['decided']} decided, {c['draws']} draws, {c['timeouts']} timeouts)",
            f"Duration (s): min={d['min']}, median={d['median']}, p75={d['p75']}, max={d['max']}",
        ]
        if payload.get("focus_summary"):
            fs = payload["focus_summary"]
            lines.append(
                f"Focus `{fs['focus']}`: {fs['wins']}W-{fs['losses']}L-{fs['draws']}D "
                f"(win rate={fs['win_rate']})"
            )
        if payload["checkpoint_curves"]:
            lines.extend(["", "| Time (s) | n | All Metal Med | All Eco Med | All Dmg Med |", "| --- | --- | --- | --- | --- |"])
            for row in payload["checkpoint_curves"]:
                all_s = row["all_sides"]
                lines.append(
                    f"| {row['seconds']} | {row['samples']} | {all_s['metal_produced']['median']} | "
                    f"{all_s['effective_eco']['median']} | {all_s['damage_dealt']['median']} |"
                )
        for key, items in payload["outliers"].items():
            if items:
                lines.append(f"\n**Outliers ({key}):**")
                for item in items:
                    lines.append(f"- `{item['id']}` ({item['map']}): {item['detail']}")
        return "\n".join(lines)

    if command == "compare":
        a, b, d = payload["cohort_a"], payload["cohort_b"], payload["deltas_b_minus_a"]
        lines = [
            f"### Comparison: {b['label']} minus {a['label']}",
            f"- Games: {a['counts']['analyzed']} vs {b['counts']['analyzed']}",
            f"- Win-rate delta (B - A): {d['win_rate_delta']}",
            f"- Median duration delta (s): {d['median_duration_delta_seconds']}",
        ]
        if d["checkpoint_deltas"]:
            lines.extend(["", "| Time (s) | Metal Med Delta | Eco Med Delta | Dmg Med Delta |", "| --- | --- | --- | --- |"])
            for row in d["checkpoint_deltas"]:
                lines.append(
                    f"| {row['seconds']} | {row.get('metal_produced_median_delta')} | "
                    f"{row.get('effective_eco_median_delta')} | {row.get('damage_dealt_median_delta')} |"
                )
        return "\n".join(lines)

    if command == "search-logs":
        lines = [
            f"### Log Search ({payload['runs_scanned']} scanned, {payload['runs_with_hits']} with hits, {payload['total_hits']} total hits)",
        ]
        for g in payload.get("grouped_matches", [])[:25]:
            lines.append(f"- ({g['runs_affected']} runs, {g['total_hits']}x, e.g. `{g['sample_run_id']}`) {g['message']}")
        for r in payload.get("runs", [])[:25]:
            lines.append(f"- `{r['run_id']}`: {r['hit_count']} hits")
        return "\n".join(lines)

    if command == "audit":
        lines = [
            f"### Match Health Audit: `{payload['run_id']}` ({payload.get('map') or 'unknown'}, {payload.get('outcome') or 'unknown'})",
            f"Flags: **{len(payload['flags'])}**",
            "",
            "| Team | AI | Side | mProd | eConv% | eWaste% | Idle BP% | Eco BP% | mStall(s) | eStall(s) |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for t in payload["teams"]:
            lines.append(
                f"| T{t['team']} | {t.get('ai') or '-'} | S{t['side']} | {t['metal_produced']:.0f} | "
                f"{t['e_conv_pct'] if t.get('e_conv_pct') is not None else '-'} | "
                f"{t['e_waste_pct'] if t.get('e_waste_pct') is not None else '-'} | "
                f"{t['idle_bp_pct'] if t.get('idle_bp_pct') is not None else '-'} | "
                f"{t['eco_bp_pct'] if t.get('eco_bp_pct') is not None else '-'} | "
                f"{t['metal_stall_sec']:.0f} | {t['energy_stall_sec']:.0f} |"
            )
        if payload["flags"]:
            lines.extend(["", "**Anomalies:**"])
            for f in payload["flags"]:
                lines.append(f"- **[{f['severity']}]** `{f['code']}` (T{f['team']}): {f['detail']}")
        else:
            lines.extend(["", "No health anomalies flagged."])
        return "\n".join(lines)

    return json.dumps(payload, indent=2)


def audit_match_health(repo_root: str | Path, *, run_id: str) -> dict[str, Any]:
    """Audit per-team health metrics from `result.json`, `barai-gadgets.log`, and `infolog.txt` (even on wins)."""
    match_dir = Path(repo_root) / "data" / "studio-matches" / "matches" / run_id
    if not match_dir.is_dir():
        raise ValueError(f"Match directory not found: {match_dir}")
    result_path = match_dir / "result.json"
    result_data: dict[str, Any] = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}

    teams_raw = (result_data.get("telemetry") or {}).get("teams") or []
    waste_by_team: dict[int, dict[str, float]] = {}
    nano_by_team: dict[int, dict[str, float]] = {}

    gadgets_path = match_dir / "barai-gadgets.log"
    if gadgets_path.is_file():
        re_waste = re.compile(r"\[BARAI_WASTE\]\s+frame=(\d+)\s+team=(\d+)\s+mWaste=([0-9.]+)\s+mMade=([0-9.]+)\s+eWaste=([0-9.]+)\s+eMade=([0-9.]+)\s+eConv=([0-9.]+)")
        re_nano = re.compile(r"\[BARAI_NANO\]\s+frame=(\d+)\s+team=(\d+)\s+n=([0-9.]+)\s+bp=([0-9.]+)\s+units=([0-9.]+)\s+eco=([0-9.]+)\s+struct=([0-9.]+)\s+repair=([0-9.]+)\s+idle=([0-9.]+)\s+ally=([0-9.]+)")
        for line in gadgets_path.read_text(encoding="utf-8", errors="replace").splitlines():
            mw = re_waste.search(line)
            if mw:
                tid = int(mw.group(2))
                waste_by_team[tid] = {
                    "frame": float(mw.group(1)),
                    "mWaste": float(mw.group(3)),
                    "mMade": float(mw.group(4)),
                    "eWaste": float(mw.group(5)),
                    "eMade": float(mw.group(6)),
                    "eConv": float(mw.group(7)),
                }
                continue
            mn = re_nano.search(line)
            if mn:
                tid = int(mn.group(2))
                acc = nano_by_team.setdefault(tid, {"bp": 0.0, "idle": 0.0, "eco": 0.0, "repair": 0.0, "samples": 0.0})
                acc["bp"] += float(mn.group(4))
                acc["idle"] += float(mn.group(9))
                acc["eco"] += float(mn.group(6))
                acc["repair"] += float(mn.group(8))
                acc["samples"] += 1.0

    z_start_water: dict[int, int] = {}
    z_spawn_delta: dict[int, float] = {}
    z_chokes_empty: set[int] = set()
    z_max_reclaim: dict[int, float] = {}
    z_metrics_seen: set[int] = set()
    infolog_path = match_dir / "infolog.txt"
    if infolog_path.is_file():
        re_start = re.compile(r"\[ZATHRAS_START\]\s+team=(\d+).*?\bwater=(\d+)")
        re_spawn = re.compile(r"\[ZATHRAS_SPAWN\]\s+team=(\d+).*?\bdelta=([0-9.]+)")
        re_chokes = re.compile(r"\[ZATHRAS_CHOKES\]\s+team=(\d+).*?\bchokes=\[\]")
        re_metrics = re.compile(r"\[ZATHRAS_METRICS\]\s+team=(\d+).*?\breclaim=([0-9.]+)")
        for line in infolog_path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re_start.search(line)
            if m:
                z_start_water[int(m.group(1))] = int(m.group(2))
                continue
            m = re_spawn.search(line)
            if m:
                z_spawn_delta[int(m.group(1))] = float(m.group(2))
                continue
            m = re_chokes.search(line)
            if m:
                z_chokes_empty.add(int(m.group(1)))
                continue
            m = re_metrics.search(line)
            if m:
                tid = int(m.group(1))
                z_metrics_seen.add(tid)
                z_max_reclaim[tid] = max(z_max_reclaim.get(tid, 0.0), float(m.group(2)))

    teams_out: list[dict[str, Any]] = []
    flags: list[dict[str, Any]] = []
    max_mprod_by_side: dict[int, float] = {}
    for entry in teams_raw:
        tid = int(entry.get("team", -1))
        side = int(entry.get("side", 0))
        stats = entry.get("stats") or {}
        mprod = float(stats.get("metal_produced") or 0.0)
        eprod = float(stats.get("energy_produced") or 0.0)
        m_stall = float(stats.get("metal_stall_sec") or 0.0)
        e_stall = float(stats.get("energy_stall_sec") or 0.0)
        max_mprod_by_side[side] = max(max_mprod_by_side.get(side, 0.0), mprod)
        w = waste_by_team.get(tid)
        e_conv_pct = round(100.0 * w["eConv"] / w["eMade"], 1) if w and w["eMade"] > 0 else None
        e_waste_pct = round(100.0 * w["eWaste"] / w["eMade"], 2) if w and w["eMade"] > 0 else None
        n = nano_by_team.get(tid)
        idle_bp_pct = round(100.0 * n["idle"] / n["bp"], 1) if n and n["bp"] > 0 else None
        eco_bp_pct = round(100.0 * n["eco"] / n["bp"], 1) if n and n["bp"] > 0 else None
        row = {
            "team": tid,
            "side": side,
            "ai": entry.get("ai"),
            "metal_produced": mprod,
            "energy_produced": eprod,
            "metal_stall_sec": m_stall,
            "energy_stall_sec": e_stall,
            "e_conv_pct": e_conv_pct,
            "e_waste_pct": e_waste_pct,
            "idle_bp_pct": idle_bp_pct,
            "eco_bp_pct": eco_bp_pct,
        }
        teams_out.append(row)
        if idle_bp_pct is not None and idle_bp_pct > 35.0:
            flags.append({"severity": "WARN", "code": "high_idle_nano", "team": tid, "detail": f"idle BP {idle_bp_pct}% (>35%)"})
        if e_conv_pct is not None and e_conv_pct < 35.0 and eprod > 2_000_000.0:
            flags.append({"severity": "WARN", "code": "low_e_conv", "team": tid, "detail": f"eConv {e_conv_pct}% (<35%) with eProd={eprod:.0f}"})
        if tid in z_metrics_seen and z_max_reclaim.get(tid, 0.0) == 0.0:
            flags.append({"severity": "INFO", "code": "zero_reclaim_metric", "team": tid, "detail": "reclaim=0 across all [ZATHRAS_METRICS]"})
        if tid in z_chokes_empty:
            flags.append({"severity": "INFO", "code": "empty_chokes", "team": tid, "detail": "chokes=[] reported at match start"})
        if tid in z_spawn_delta and z_spawn_delta[tid] > 1000.0:
            flags.append({"severity": "WARN", "code": "spawn_drift", "team": tid, "detail": f"actual spawn drifted {z_spawn_delta[tid]:.0f}e from chosen"})

    for row in teams_out:
        side_max = max_mprod_by_side.get(row["side"], 0.0)
        if side_max > 0.0 and row["metal_produced"] < side_max * 0.40:
            flags.append({
                "severity": "WARN",
                "code": "lopsided_teammate_metal",
                "team": row["team"],
                "detail": f"mProd={row['metal_produced']:.0f} is <40% of side max {side_max:.0f}",
            })

    return {
        "run_id": run_id,
        "map": result_data.get("map"),
        "outcome": result_data.get("outcome"),
        "teams": teams_out,
        "flags": flags,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analyze BAR .sdfz replays and Studio match logs.")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help="Repository root path")
    parser.add_argument("--bar-root", default=None, help="Optional BAR install root override")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List replays and Studio matches")
    p_list.add_argument("--source", choices=sorted(_VALID_SOURCES), default="both")
    p_list.add_argument("--query", default="")
    p_list.add_argument("--mode", choices=["", "pvp", "vs-ai", "ai-vs-ai"], default="")
    p_list.add_argument("--map", dest="map_name", default="")
    p_list.add_argument("--project", default=None)
    p_list.add_argument("--profile", default=None)
    p_list.add_argument("--has-demo-only", action="store_true")
    p_list.add_argument("--offset", type=int, default=0)
    p_list.add_argument("--limit", type=int, default=25)
    p_list.add_argument("--format", choices=["json", "markdown"], default="json")

    p_tl = sub.add_parser("timeline", help="Analyze a single match or replay timeline")
    group = p_tl.add_mutually_exclusive_group(required=True)
    group.add_argument("--run-id", default=None)
    group.add_argument("--file", dest="replay_file", default=None)
    p_tl.add_argument("--interval", type=int, default=60)
    p_tl.add_argument("--no-diagnostics", action="store_true")
    p_tl.add_argument("--format", choices=["json", "markdown"], default="json")

    p_sum = sub.add_parser("summarize", help="Summarize a cohort of replays/matches")
    p_sum.add_argument("--source", choices=sorted(_VALID_SOURCES), default="both")
    p_sum.add_argument("--experiment-id", default=None)
    p_sum.add_argument("--run-id", dest="run_ids", action="append", default=None)
    p_sum.add_argument("--file", dest="replay_files", action="append", default=None)
    p_sum.add_argument("--project", default=None)
    p_sum.add_argument("--profile", default=None)
    p_sum.add_argument("--map", dest="map_name", default=None)
    p_sum.add_argument("--query", default="")
    p_sum.add_argument("--mode", choices=["", "pvp", "vs-ai", "ai-vs-ai"], default="")
    p_sum.add_argument("--faction", default=None)
    p_sum.add_argument("--focus", default=None)
    p_sum.add_argument("--limit", type=int, default=100)
    p_sum.add_argument("--format", choices=["json", "markdown"], default="json")

    p_cmp = sub.add_parser("compare", help="Compare two cohorts defined as JSON objects")
    p_cmp.add_argument("--a-json", required=True, help="JSON object describing cohort A filters")
    p_cmp.add_argument("--b-json", required=True, help="JSON object describing cohort B filters")
    p_cmp.add_argument("--format", choices=["json", "markdown"], default="json")

    p_log = sub.add_parser("search-logs", help="Search across Studio match infolog.txt files")
    p_log.add_argument("--preset", choices=sorted(_LOG_PRESETS), default=None)
    p_log.add_argument("--pattern", default=None)
    p_log.add_argument("--experiment-id", default=None)
    p_log.add_argument("--run-id", dest="run_ids", action="append", default=None)
    p_log.add_argument("--project", default=None)
    p_log.add_argument("--profile", default=None)
    p_log.add_argument("--map", dest="map_name", default=None)
    p_log.add_argument("--max-runs", type=int, default=50)
    p_log.add_argument("--no-dedupe", action="store_true")
    p_log.add_argument("--context-lines", type=int, default=0)
    p_log.add_argument("--format", choices=["json", "markdown"], default="json")

    p_aud = sub.add_parser("audit", help="Audit per-team health metrics (including wins)")
    p_aud.add_argument("--run-id", required=True)
    p_aud.add_argument("--format", choices=["json", "markdown"], default="json")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            payload = list_replays(
                args.repo, args.bar_root, source=args.source, offset=args.offset, limit=args.limit,
                query=args.query, mode=args.mode, map_name=args.map_name, project=args.project,
                profile=args.profile, has_demo_only=args.has_demo_only,
            )
        elif args.command == "timeline":
            payload = analyze_timeline(
                args.repo, args.bar_root, run_id=args.run_id, replay_file=args.replay_file,
                interval_seconds=args.interval, include_diagnostics=not args.no_diagnostics,
            )
        elif args.command == "summarize":
            payload = summarize_replays(
                args.repo, args.bar_root, source=args.source, experiment_id=args.experiment_id,
                run_ids=args.run_ids, replay_files=args.replay_files, project=args.project,
                profile=args.profile, map_name=args.map_name, query=args.query, mode=args.mode,
                faction=args.faction, focus=args.focus, limit=args.limit,
            )
        elif args.command == "compare":
            payload = compare_cohorts(
                args.repo, args.bar_root,
                cohort_a=json.loads(args.a_json), cohort_b=json.loads(args.b_json),
            )
        elif args.command == "search-logs":
            payload = search_match_logs(
                args.repo, run_ids=args.run_ids, experiment_id=args.experiment_id,
                project=args.project, profile=args.profile, map_name=args.map_name,
                pattern=args.pattern, preset=args.preset, context_lines=args.context_lines,
                max_runs=args.max_runs, dedupe=not args.no_dedupe,
            )
        elif args.command == "audit":
            payload = audit_match_health(args.repo, run_id=args.run_id)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
    except (ValueError, json.JSONDecodeError, headless.MatchError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    if args.format == "markdown":
        print(_format_markdown(args.command, payload))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

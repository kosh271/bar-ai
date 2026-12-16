"""Read the setup and team statistics in local BAR replay files."""

from __future__ import annotations

import gzip
import math
import os
import re
import stat
import struct
import threading
import zlib
from pathlib import Path

from .headless import MatchError, artifact_stat, open_artifact

# Recoil's DemoFileHeader v5 and packed TeamStatistics, in little endian.
_HEADER = struct.Struct("<16sii256s16sQ12i")
_TEAM_SAMPLE = struct.Struct("<i12f7i")
_STAT_NAMES = (
    "metal_used", "energy_used", "metal_produced", "energy_produced", "metal_excess", "energy_excess",
    "metal_received", "energy_received", "metal_sent", "energy_sent", "damage_dealt", "damage_received",
    "units_produced", "units_died", "units_received", "units_sent", "units_captured", "units_lost_to_capture",
    "units_killed",
)
_MAX_SCRIPT = 4 * 1024**2
_MAX_STREAM = 512 * 1024**2
_MAX_STATS = 16 * 1024**2
_MAX_TEAMS = 255
_READ_ERRORS = (MatchError, OSError, EOFError, ValueError, zlib.error)
_SECTION = re.compile(r"(allyteam|team|player|ai)(0|[1-9][0-9]{0,2})")
_TOKEN = re.compile(
    r"\s+|//[^\n]*|/\*[\s\S]*?\*/|\[([^\]\r\n]+)\]|([{}])"
    r'|([^\s=\[\]{};]+)[ \t]*=[ \t]*(?:"([^"\r\n]*)"[ \t]*|([^;\r\n]*));+'
)


def _read_exact(stream, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("The replay is incomplete.")
    return data


def _setup(data: bytes) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Read [GAME] and its roster sections, skipping nested settings as data."""
    script = data.decode("utf-8", errors="replace").strip("\0")
    game, roster, stack = {}, {}, []
    pending = None
    position = 0
    while position < len(script):
        token = _TOKEN.match(script, position)
        if token is None:
            raise ValueError("Invalid replay start script.")
        position = token.end()
        section, brace, key, quoted, plain = token.groups()
        if section is not None and pending is None:
            pending = section.strip().casefold()
        elif brace == "{" and pending is not None:
            if stack == ["game"] and _SECTION.fullmatch(pending):
                roster[pending] = {}
            stack.append(pending)
            pending = None
        elif brace == "}" and stack and pending is None:
            stack.pop()
        elif key is not None and pending is None:
            fields = None
            if stack == ["game"]:
                fields = game
            elif len(stack) == 2 and stack[0] == "game":
                fields = roster.get(stack[1])
            elif (len(stack) == 3 and stack[0] == "game"
                  and stack[1].startswith("ai") and stack[2] == "options"):
                fields = roster.get(stack[1])
                if fields is not None:
                    fields[f"option:{key.casefold()}"] = (quoted if quoted is not None else plain).strip()
                    fields = None
            if fields is not None:
                fields[key.casefold()] = (quoted if quoted is not None else plain).strip()
        elif section is not None or brace is not None or key is not None:
            raise ValueError("Invalid replay start script.")
    if stack or pending is not None or not game.get("mapname"):
        raise ValueError("Missing game setup in replay.")
    return game, roster


def _slot(value: str | None) -> int | None:
    if value and re.fullmatch(r"[0-9]{1,3}", value) and int(value) < _MAX_TEAMS:
        return int(value)
    return None


def _roster(sections: dict[str, dict[str, str]], *, include_bot_details: bool = False) -> list[dict]:
    slots = []
    for section, values in sections.items():
        kind, index = _SECTION.fullmatch(section).groups()
        if int(index) < _MAX_TEAMS:
            slots.append((int(index), kind, values))
    slots.sort()
    # Recoil compacts sparse script IDs before writing team samples and winners.
    allies = {slot: index for index, slot in enumerate(slot for slot, kind, _ in slots if kind == "allyteam")}
    teams = {}
    for slot, kind, values in slots:
        if kind == "team":
            team_entry = {
                "team": len(teams), "ally_team": allies.get(_slot(values.get("allyteam", "0"))),
                "faction": values.get("side", "")[:60], "players": [], "bots": [],
            }
            if include_bot_details:
                team_entry["bot_details"] = []
            teams[slot] = team_entry
    for index, kind, values in slots:
        if kind not in {"player", "ai"}:
            continue
        team = teams.get(_slot(values.get("team")))
        if team is None:
            continue
        if kind == "player" and values.get("spectator", "0").casefold() in {"0", "false", ""}:
            team["players"].append((values.get("name") or f"Player {index + 1}")[:160])
        elif kind == "ai":
            bot_name = (values.get("name") or values.get("shortname") or "AI")[:160]
            team["bots"].append(bot_name)
            if include_bot_details:
                team["bot_details"].append({
                    "name": bot_name,
                    "short_name": (values.get("shortname") or "")[:120],
                    "version": (values.get("version") or "")[:80],
                    "profile": (values.get("option:profile") or values.get("profile") or "")[:120],
                })
    return sorted((team for team in teams.values() if team["ally_team"] is not None and (team["players"] or team["bots"])),
                  key=lambda team: (team["ally_team"], team["team"]))


def _unpack_sample(raw: bytes) -> tuple[int, dict[str, float | None]]:
    frame, *values = _TEAM_SAMPLE.unpack(raw)
    return frame, {
        key: value if math.isfinite(value) else None for key, value in zip(_STAT_NAMES, values)
    }


def _team_totals(stream, teams: list[dict], num_teams: int, size: int) -> None:
    counts = struct.unpack(f"<{num_teams}I", _read_exact(stream, num_teams * 4))
    if num_teams * 4 + sum(counts) * _TEAM_SAMPLE.size != size:
        raise ValueError("Invalid replay team statistics.")
    by_team = {team["team"]: team for team in teams}
    for index, count in enumerate(counts):
        if not count:
            continue
        stream.seek((count - 1) * _TEAM_SAMPLE.size, os.SEEK_CUR)
        frame, stats = _unpack_sample(_read_exact(stream, _TEAM_SAMPLE.size))
        if index in by_team and frame >= 0:
            by_team[index]["sample_seconds"] = frame / 30  # Recoil simulation frames per second
            by_team[index]["stats"] = stats


def _team_series(stream, teams: list[dict], num_teams: int, size: int) -> None:
    counts = struct.unpack(f"<{num_teams}I", _read_exact(stream, num_teams * 4))
    if num_teams * 4 + sum(counts) * _TEAM_SAMPLE.size != size:
        raise ValueError("Invalid replay team statistics.")
    by_team = {team["team"]: team for team in teams}
    for index, count in enumerate(counts):
        if not count:
            continue
        if index not in by_team:
            stream.seek(count * _TEAM_SAMPLE.size, os.SEEK_CUR)
            continue
        series = []
        last_frame = None
        last_stats = None
        for _ in range(count):
            frame, stats = _unpack_sample(_read_exact(stream, _TEAM_SAMPLE.size))
            if frame >= 0:
                series.append({"seconds": frame / 30, "stats": stats})
                last_frame = frame
                last_stats = stats
        if series:
            by_team[index]["series"] = series
            by_team[index]["sample_seconds"] = last_frame / 30
            by_team[index]["stats"] = last_stats


def read_replay_artifact(
    base: Path, *parts: str, details: bool = False, include_series: bool = False,
    include_ai_only: bool = False, include_bot_details: bool = False,
) -> dict | None:
    """Read a local .sdfz replay file safely under a trusted base directory."""
    with open_artifact(base, *parts) as raw, gzip.GzipFile(fileobj=raw) as stream:
        (magic, version, header_size, engine, game_id, timestamp, script_size, stream_size, game_time,
         _wall_time, num_players, player_size, player_elem_size, num_teams, team_size, team_elem_size,
         _stat_period, winners_size) = _HEADER.unpack(_read_exact(stream, _HEADER.size))
        if magic != b"spring demofile\0" or version != 5 or not _HEADER.size <= header_size <= 4096:
            raise ValueError("Unsupported replay format.")
        if not (0 < script_size <= _MAX_SCRIPT and 0 < stream_size and 0 <= game_time
                and 0 <= num_teams <= _MAX_TEAMS and 0 <= winners_size <= _MAX_TEAMS
                and 0 <= player_size <= _MAX_STATS and 0 <= team_size <= _MAX_STATS
                and 0 <= timestamp < 253402300800):
            raise ValueError("Invalid or incomplete replay header.")
        stream.seek(header_size)
        game, sections = _setup(_read_exact(stream, script_size))
        teams = _roster(sections, include_bot_details=include_bot_details)
        sides: dict[int, dict] = {}
        for team in teams:
            side = sides.setdefault(team["ally_team"], {"ally_team": team["ally_team"], "players": [], "bots": []})
            side["players"].extend(team["players"])
            side["bots"].extend(team["bots"])
            if include_bot_details:
                side.setdefault("bot_details", []).extend(team.get("bot_details", []))
                if team.get("faction"):
                    factions = side.setdefault("factions", [])
                    if team["faction"] not in factions:
                        factions.append(team["faction"])
        human_sides = sum(bool(side["players"]) for side in sides.values())
        if len(sides) < 2 or (not include_ai_only and not human_sides):
            return None
        has_stats = (stream_size <= _MAX_STREAM and num_teams > 0 and team_elem_size == _TEAM_SAMPLE.size
                     and team_size > num_teams * 4 and num_players >= 0 and player_elem_size > 0
                     and player_size == num_players * player_elem_size)
        mode = "pvp" if human_sides > 1 else ("vs-ai" if human_sides == 1 else "ai-vs-ai")
        replay = {
            "filename": parts[-1], "game_id": game_id.hex() if any(game_id) else None, "timestamp": timestamp,
            "map": game["mapname"][:512], "game": game.get("gametype", "")[:256],
            "engine": engine.split(b"\0", 1)[0].decode("utf-8", errors="replace"),
            "game_seconds": game_time or None, "sides": list(sides.values()), "has_stats": has_stats,
            "mode": mode,
        }
        if details:
            replay.update(teams=teams, winners=None)
            if has_stats:
                try:
                    stream.seek(header_size + script_size + stream_size)
                    winners = list(_read_exact(stream, winners_size))
                    stream.seek(player_size, os.SEEK_CUR)
                    if include_series:
                        _team_series(stream, teams, num_teams, team_size)
                    else:
                        _team_totals(stream, teams, num_teams, team_size)
                    # Reading through the gzip footer verifies the streamed data and its checksum.
                    if stream.read(1):
                        raise ValueError("Unexpected data after replay statistics.")
                    replay["winners"] = winners
                    replay["has_stats"] = any("stats" in team for team in teams)
                except _READ_ERRORS:
                    for team in teams:
                        team.pop("stats", None)
                        team.pop("sample_seconds", None)
                        team.pop("series", None)
                    replay["has_stats"] = False
        return replay


def _read_replay(root: Path, filename: str, *, details: bool = False) -> dict | None:
    return read_replay_artifact(root, "data", "demos", filename, details=details)


class ReplayHistory:
    """Index replay headers on demand and refresh entries whose source file changes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._root: Path | None = None
        self._index: dict[str, tuple[tuple[int, ...], dict | None, bool]] = {}
        self._all_root: Path | None = None
        self._all_index: dict[str, tuple[tuple[int, ...], dict | None, bool]] = {}

    def _scan(self, root: Path, *, include_ai_only: bool = False) -> tuple[list[dict], bool, int]:
        with self._lock:
            index_attr = "_all_index" if include_ai_only else "_index"
            root_attr = "_all_root" if include_ai_only else "_root"
            if root != getattr(self, root_attr):
                setattr(self, root_attr, root)
                setattr(self, index_attr, {})
            index = getattr(self, index_attr)
            try:
                artifact_stat(root, "data", "demos", directory=True)
            except FileNotFoundError:
                setattr(self, index_attr, {})
                return [], False, 0
            current = {}
            with os.scandir(root / "data" / "demos") as files:
                for entry in files:
                    if not entry.name.casefold().endswith(".sdfz"):
                        continue
                    try:
                        source = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if (not stat.S_ISREG(source.st_mode)
                            or getattr(source, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        continue
                    signature = (source.st_size, source.st_mtime_ns, source.st_ctime_ns, source.st_ino)
                    cached = index.get(entry.name)
                    # BAR may still have a new file open when the scan first sees it.
                    if cached and signature == cached[0] and not cached[2]:
                        current[entry.name] = cached
                        continue
                    try:
                        replay = read_replay_artifact(
                            root, "data", "demos", entry.name,
                            include_ai_only=include_ai_only, include_bot_details=include_ai_only,
                        )
                        current[entry.name] = (signature, replay, False)
                    except _READ_ERRORS:
                        current[entry.name] = (signature, None, True)
            setattr(self, index_attr, current)
        def preference(row):
            return row["has_stats"], row["game_seconds"] or 0, row["filename"]

        unique = {}
        skipped = 0
        for _, game, unreadable in current.values():
            skipped += unreadable
            if game is not None:
                key = game["game_id"] or game["filename"]
                previous = unique.get(key)
                if previous is None or preference(game) > preference(previous):
                    unique[key] = game
        return list(unique.values()), True, skipped

    def scan_all(self, root: Path | None) -> tuple[list[dict], bool, int]:
        """Return all readable .sdfz replays (including AI-vs-AI) under root/data/demos."""
        if root is None:
            return [], False, 0
        return self._scan(root, include_ai_only=True)

    def list_all(
        self, root: Path | None, *, offset: int = 0, limit: int = 50,
        query: str = "", mode: str = "", map_name: str = "",
    ) -> dict:
        if offset < 0 or not 1 <= limit <= 100 or mode not in {"", "pvp", "vs-ai", "ai-vs-ai"} or len(query) > 256:
            raise ValueError("Invalid replay filter or page size.")
        games, found, skipped = self.scan_all(root)
        terms = query.casefold().split()
        map_needle = map_name.casefold().strip()
        matches = []
        for game in games:
            if mode and game["mode"] != mode:
                continue
            if map_needle and map_needle not in game["map"].casefold():
                continue
            names = [name for side in game["sides"] for name in side["players"] + side["bots"]]
            for side in game["sides"]:
                for bot in side.get("bot_details", []):
                    for value in (bot.get("short_name"), bot.get("profile")):
                        if value:
                            names.append(value)
            haystack = " ".join([game["map"], *names]).casefold()
            if all(term in haystack for term in terms):
                matches.append({key: value for key, value in game.items() if key != "game_id"})
        matches.sort(key=lambda game: (game["timestamp"], game["filename"]), reverse=True)
        return {"games": matches[offset:offset + limit], "total": len(matches), "skipped": skipped,
                "source": "ready" if found else "missing" if root is not None else "unconfigured",
                "next_offset": offset + limit if offset + limit < len(matches) else None}

    def page(self, root: Path | None, *, offset: int, limit: int, query: str, mode: str) -> dict:
        if not 1 <= limit <= 100 or mode not in {"", "pvp", "vs-ai"} or len(query) > 256:
            raise ValueError("Invalid played games filter or page size.")
        games, found, skipped = ([], False, 0) if root is None else self._scan(root)
        terms = query.casefold().split()
        matches = []
        for game in games:
            if mode and game["mode"] != mode:
                continue
            names = [name for side in game["sides"] for name in side["players"] + side["bots"]]
            haystack = " ".join([game["map"], *names]).casefold()
            if all(term in haystack for term in terms):
                matches.append({key: value for key, value in game.items() if key != "game_id"})
        matches.sort(key=lambda game: (game["timestamp"], game["filename"]), reverse=True)
        return {"games": matches[offset:offset + limit], "total": len(matches), "skipped": skipped,
                "source": "ready" if found else "missing" if root is not None else "unconfigured",
                "next_offset": offset + limit if offset + limit < len(matches) else None}

    def details(self, root: Path | None, filename: str) -> dict:
        if (root is None or not re.fullmatch(r"[^/\\:\x00-\x1f]{1,255}\.sdfz", filename, re.IGNORECASE)
                or Path(filename).name != filename):
            raise ValueError("Choose a local replay from Played games.")
        try:
            game = _read_replay(root, filename, details=True)
        except _READ_ERRORS as error:
            raise ValueError("This replay is missing, unreadable, or unsupported.") from error
        if game is None:
            raise ValueError("This replay has no opposing sides with human participants.")
        game.pop("game_id")
        return game

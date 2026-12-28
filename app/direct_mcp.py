"""Standalone direct MCP server for BAR AI Studio (no running Studio HTTP server required)."""

import argparse
import asyncio
from datetime import datetime
from functools import wraps
import json
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Annotated, Any, Literal

from . import (
    discovery,
    headless,
    installation,
    native_build,
    native_runtime,
    profile_sync,
    profile_text,
    projects,
    replay_analysis,
    rust_build,
    rust_workspace,
    settings,
    studio_matches,
    studio_sweeps,
)
from .studio_mcp import _status, _text_page, _validate_text_page


class DirectMcpError(Exception):
    """A rejected or invalid direct MCP request."""


class DirectStudio:
    """In-process façade over BAR AI Studio storage, builds, installs, and MatchService."""

    def __init__(self, repo_root: str | Path, bar_root: str | Path | None = None) -> None:
        self.repo = Path(repo_root).expanduser().resolve()
        self.bar_root_override = Path(bar_root).expanduser().resolve() if bar_root is not None else None
        self.projects_root = self.repo / "projects"
        self.settings_path = self.repo / "data" / "settings.json"
        self.build_root = self.repo / "data" / "native-builds"
        self.write_lock = threading.RLock()
        self.match_service = studio_matches.MatchService(self.repo, projects_root=self.projects_root)

    def installation_info(self) -> tuple[Path, Path, str]:
        loaded = settings.load_settings(self.settings_path)
        if self.bar_root_override is not None:
            bar_root = self.bar_root_override
            engine = loaded.engine if loaded and loaded.engine else ""
        else:
            if loaded is None or not loaded.bar_root or not loaded.engine:
                raise DirectMcpError("data/settings.json must define bar_root and engine.")
            bar_root = Path(loaded.bar_root)
            engine = loaded.engine
        selected = discovery.discover(bar_root)
        if not engine:
            if not selected.engines:
                raise DirectMcpError(f"No BAR engines found under {bar_root}.")
            engine = selected.engines[0]
        return bar_root, selected.data, engine

    def bar_root_for_analysis(self) -> Path | None:
        if self.bar_root_override is not None:
            return self.bar_root_override
        loaded = settings.load_settings(self.settings_path)
        return Path(loaded.bar_root) if loaded and loaded.bar_root else None

    def project_path(self, project: str) -> Path:
        return projects.project_path(self.projects_root, project)

    def profile_path(self, project: str, profile: str) -> tuple[Path, Path]:
        proj = self.project_path(project)
        prof = projects._profile_path(proj, profile)
        return proj, prof


def _read_profile_entry(profile_dir: Path, path: str) -> dict[str, Any]:
    rel = profile_sync._validate_relative_path(path)
    target = profile_sync._check_regular_file(profile_dir, rel)
    raw = profile_text.read(target)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DirectMcpError(f"Profile file must be UTF-8: {path}") from error
    return {"path": rel.as_posix(), "sha256": profile_text.digest(raw), "text": text}


def create_server(repo_root: str | Path, bar_root: str | Path | None = None):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    from pydantic import BaseModel, ConfigDict, Field

    direct = DirectStudio(repo_root, bar_root)
    FixedFaction = Literal["Armada", "Cortex", "Legion"]

    class Player(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        short_name: str
        version: str = ""
        profile: str = ""
        faction: Literal["Armada", "Cortex", "Legion", "Rotate", "Random"]
        ally: Literal[0, 1]
        handicap: int = Field(default=0, ge=0, le=100)

    class MatchPlayer(Player):
        faction: FixedFaction

    class BenchmarkSeries(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        games: int = Field(default=1, ge=1, le=100)
        maps: list[str] | None = Field(default=None, min_length=1)
        swap_sides: bool = False
        faction_pairs: list[Annotated[list[FixedFaction], Field(min_length=2, max_length=2)]] | None = None

    class Sweep(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        project: str
        profile: str
        path: str
        line: int
        column: int
        values: list[int | float]
        sha256: str | None = None

    class StartOptions(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        starting_metal: int = Field(ge=0, le=10_000)
        starting_energy: int = Field(ge=0, le=10_000)
        starter_base: bool
        build_turret: bool
        start_box: Literal[
            "default", "north_south", "east_west", "nw_se", "ne_sw", "random", "full_map"
        ] | None = None
        extra_units: bool | None = None
        deathmode: Literal["killall", "com", "neverend"] | None = None
        tweakdefs: str | None = Field(default=None, max_length=65_536)
        tweakunits: str | None = Field(default=None, max_length=65_536)
        modoptions: dict[str, str | int | float | bool] | None = None

    class CohortSpec(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        label: str
        source: Literal["replays", "matches", "both"] = "both"
        experiment_id: str | None = None
        run_ids: list[str] | None = None
        replay_files: list[str] | None = None
        project: str | None = None
        profile: str | None = None
        map_name: str | None = None
        query: str = ""
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = ""
        faction: str | None = None
        focus: str | None = None
        min_seconds: float | None = None
        max_seconds: float | None = None
        limit: int = Field(default=100, ge=1, le=200)

    mcp = FastMCP(
        "BAR AI Studio Direct",
        log_level="WARNING",
        instructions=(
            "Direct standalone control of local BAR AI Studio projects, Rust DLL builds, "
            "champion version pinning, headless matches/experiments/sweeps, and .sdfz replay "
            "analysis — no running Studio HTTP server required. Always use explicit startboxes "
            "(never start_box='default') for headless matches unless asked otherwise."
        ),
    )
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    starts_work = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
    changes_state = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

    def register_tool(*, annotations: ToolAnnotations):
        def decorate(function):
            @wraps(function)
            async def run(**arguments):
                try:
                    return await asyncio.to_thread(function, **arguments)
                except (
                    DirectMcpError,
                    ValueError,
                    OSError,
                    headless.MatchError,
                    installation.InstallationError,
                    projects.ProjectError,
                    native_build.BuildError,
                    native_build.BuildCancelled,
                    settings.SettingsError,
                ) as error:
                    raise DirectMcpError(str(error)) from error

            return mcp.tool(annotations=annotations)(run)

        return decorate

    # --- Projects & Profiles ---

    @register_tool(annotations=read_only)
    def list_projects() -> dict[str, Any]:
        """List Studio projects, profile keys/names, and any workspace issues."""
        found, issues = [], []
        if direct.projects_root.is_dir():
            for entry in sorted(direct.projects_root.iterdir(), key=lambda p: p.name.casefold()):
                if not entry.is_dir() or projects._is_link(entry):
                    continue
                if not (entry / "project.json").is_file():
                    continue
                try:
                    info = projects.project_metadata(entry)
                    profs = [{"key": k, "name": label} for k, label in projects.list_profiles(entry)]
                    rt = native_runtime.attached(entry)
                    found.append({
                        "key": entry.name,
                        "name": info["name"],
                        "default_profile": info["default_profile"],
                        "profiles": profs,
                        "native_language": "rust" if rust_workspace.enabled(entry) else ("cpp" if (entry / "cpp").is_dir() else None),
                        "runtime": rt.summary() if rt is not None else None,
                    })
                except projects.ProjectError as error:
                    issues.append(f"{entry.name}: {error}")
        return {"projects": found, "issues": issues}

    @register_tool(annotations=read_only)
    def list_profile_files(project: str, profile: str, offset: int = 0, limit: int = 100) -> dict[str, Any]:
        """Page through editable file paths and SHA-256 revision hashes in a workspace profile."""
        if offset < 0 or not 1 <= limit <= 200:
            raise DirectMcpError("Use a nonnegative offset and a limit from 1 to 200.")
        with direct.write_lock:
            _proj, prof = direct.profile_path(project, profile)
            files = []
            for rel in projects.profile_files(prof):
                raw = profile_text.read(prof / rel)
                files.append({"path": rel.as_posix(), "sha256": profile_text.digest(raw), "size_bytes": len(raw)})
        end = offset + limit
        return {"files": files[offset:end], "total_files": len(files), "next_offset": end if end < len(files) else None}

    @register_tool(annotations=read_only)
    def read_profile_file(
        project: str, profile: str, path: str,
        start_line: int = 1, line_count: int = 100,
        max_chars: int = 12000, start_column: int = 1,
    ) -> dict[str, Any]:
        """Read bounded text with a full-file SHA-256 revision hash. Continue at next_line and next_column."""
        try:
            _validate_text_page(start_line, line_count, max_chars, start_column)
            with direct.write_lock:
                _proj, prof = direct.profile_path(project, profile)
                entry = _read_profile_entry(prof, path)
            return _text_page(entry, start_line, line_count, max_chars, start_column)
        except Exception as error:
            raise DirectMcpError(str(error)) from error

    @register_tool(annotations=changes_state)
    def save_profile_file(project: str, profile: str, path: str, sha256: str, text: str) -> dict[str, Any]:
        """Replace an existing workspace profile file with complete text, guarded by its last-read SHA-256."""
        rel = profile_sync._validate_relative_path(path)
        with direct.write_lock:
            _proj, prof = direct.profile_path(project, profile)
            target = profile_sync._check_regular_file(prof, rel)
            original = profile_text.read(target).decode("utf-8")
            updated = profile_text.restore_newlines(original, text).encode("utf-8")
            profile_text.replace(prof, [(target, sha256.lower(), updated)])
            new_sha = profile_text.digest(profile_text.read(target))
        return {"path": rel.as_posix(), "sha256": new_sha}

    @register_tool(annotations=changes_state)
    def sync_profile_file(
        project: str,
        source_profile: str = "zathras",
        path: str = "config/ai.json",
        preserve_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """Sync a config/script file from source_profile to all sibling profiles, preserving identity keys (default profile_name)."""
        keys = tuple(preserve_keys) if preserve_keys is not None else ("profile_name",)
        with direct.write_lock:
            proj = direct.project_path(project)
            return profile_sync.sync_profile_file(proj, source_profile, path, preserve_keys=keys)

    # --- Rust Build, Install & Champions ---

    @register_tool(annotations=changes_state)
    def build_and_install_rust_ai(
        project: str,
        fast: bool = True,
        install: bool = True,
        sync_presets: bool = True,
        keep_build_logs: int = 5,
        allow_confirm: bool = False,
    ) -> dict[str, Any]:
        """Build a Rust AI project's DLL (fast=True uses opt-level=2, no LTO, separate cache), optionally install into BAR, and sync Studio cache."""
        if keep_build_logs < 1:
            raise DirectMcpError("keep_build_logs must be >= 1.")
        with direct.write_lock:
            proj = direct.project_path(project)
            if not rust_workspace.enabled(proj):
                raise DirectMcpError(f"Project {proj.name!r} does not have a rust/ folder.")
            from tools_for_ai_support.build_and_install_rust_ai import _build_rust, _prune_build_logs
            from tools_for_ai_support.install_ai_dll import _sync_bar_presets

            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            log_path = direct.build_root / f"cli-{proj.name}-rust-{timestamp}.log"
            runtime, elapsed = _build_rust(proj, direct.build_root, log_path, fast=fast)
            pruned_logs = _prune_build_logs(direct.build_root, proj.name, keep_build_logs)

            result: dict[str, Any] = {
                "project": proj.name,
                "build_type": "ReleaseFast" if fast else "Release",
                "build_seconds": round(elapsed, 2),
                "source_sha256": runtime.source_sha256,
                "dll_sha256": runtime.dll_sha256,
                "version": installation.runtime_version(runtime),
                "log_path": str(log_path),
                "pruned_logs": pruned_logs,
            }
            if install:
                bar_root, data, engine = direct.installation_info()

                def confirm(msg: str) -> bool:
                    if allow_confirm:
                        return True
                    raise installation.InstallationError(f"Confirmation required: {msg}")

                res = installation.install(proj, data, engine, confirm)
                status = installation.inspect_status(proj, data, engine)
                synced = direct.match_service.sync_project_ais(
                    bar_root, engine, proj.name, res.entries, res.removed_versions,
                )
                version = res.entries[0]["version"] if res.entries else result["version"]
                updated_presets = _sync_bar_presets(data, proj.name, version) if (sync_presets and version) else []
                result.update({
                    "engine": engine,
                    "installed_path": str(res.path),
                    "changed": res.changed,
                    "status": status["status"],
                    "message": status["message"],
                    "pinned_versions": status.get("pinned_versions", []),
                    "synced_cache": synced,
                    "updated_presets": updated_presets,
                    "removed_versions": list(res.removed_versions),
                })
            return result

    @register_tool(annotations=read_only)
    def get_install_status(project: str) -> dict[str, Any]:
        """Inspect whether a project is installed, up to date, and which champion versions are pinned."""
        proj = direct.project_path(project)
        _bar_root, data, engine = direct.installation_info()
        return installation.inspect_status(proj, data, engine)

    @register_tool(annotations=changes_state)
    def pin_champion(project: str, version: str | None = None, unpin_others: bool = True) -> dict[str, Any]:
        """Pin an installed managed AI version (default: current active version) so future installs preserve it for self-play."""
        with direct.write_lock:
            proj = direct.project_path(project)
            _bar_root, data, engine = direct.installation_info()
            target_version = version
            if not target_version:
                rt = native_runtime.attached(proj)
                target_version = installation.runtime_version(rt)
            pinned = installation.pin_version(data, engine, proj.name, target_version, unpin_others=unpin_others)
        return {"project": proj.name, "pinned": target_version, "pinned_versions": list(pinned)}

    @register_tool(annotations=changes_state)
    def unpin_champion(project: str, version: str) -> dict[str, Any]:
        """Remove the champion pin from a managed installed AI version."""
        with direct.write_lock:
            proj = direct.project_path(project)
            _bar_root, data, engine = direct.installation_info()
            pinned = installation.unpin_version(data, engine, proj.name, version)
        return {"project": proj.name, "unpinned": version, "pinned_versions": list(pinned)}

    @register_tool(annotations=read_only)
    def list_pinned_champions(project: str) -> dict[str, Any]:
        """List all managed installed versions pinned as champions for a project."""
        proj = direct.project_path(project)
        _bar_root, data, engine = direct.installation_info()
        pinned = installation.list_pinned(data, engine, proj.name)
        return {"project": proj.name, "engine": engine, "pinned_versions": list(pinned)}

    # --- Content, Matches & Experiments ---

    @register_tool(annotations=read_only)
    def get_installed_content() -> dict[str, Any]:
        """Get installed games, maps, and AI variants from Studio's content cache."""
        bar_root, _data, engine = direct.installation_info()
        content = direct.match_service.cached_content(bar_root, engine)
        return {"engine": engine, "scan_required": content is None, "content": content}

    @register_tool(annotations=starts_work)
    def scan_installed_content() -> dict[str, Any]:
        """Start a BAR content scan in the background. Poll get_run_status for completion."""
        bar_root, _data, engine = direct.installation_info()
        return _status(direct.match_service.scan(bar_root, engine))

    @register_tool(annotations=starts_work)
    def start_test_match(
        game: str,
        map_name: str,
        players: list[MatchPlayer],
        game_minutes: int,
        skip_smoke: bool = False,
        record_demo: bool = True,
        record_telemetry: bool = False,
        parallel_games: int | None = None,
        start_options: StartOptions | None = None,
        series: BenchmarkSeries | None = None,
    ) -> dict[str, Any]:
        """Queue a headless test match or series. Players support optional handicap (0..100). Always pass explicit start_box."""
        bar_root, _data, engine = direct.installation_info()
        return _status(direct.match_service.start(
            bar_root, engine, game, map_name,
            [p.model_dump() for p in players],
            game_minutes,
            skip_smoke=skip_smoke,
            series=series.model_dump(exclude_none=True) if series else None,
            record_demo=record_demo,
            record_telemetry=record_telemetry,
            parallel_games=parallel_games,
            start_options=start_options.model_dump(exclude_none=True) if start_options else None,
        ))

    @register_tool(annotations=starts_work)
    def start_experiment(
        game: str,
        maps: list[str],
        players: list[Player],
        game_minutes: int,
        game_limit: int | None = None,
        real_time_seconds: int | None = None,
        mode: Literal["tournament", "sweep"] = "tournament",
        sweep: Sweep | None = None,
        seed: int | None = None,
        parallel_games: int | None = None,
        start_options: StartOptions | None = None,
        record_demo: bool = False,
        limit_mode: Literal["max_games", "coverage", "full_coverage", "resolution", "faction_pairings"] = "max_games",
        win_rate_step: int | None = None,
        games_per_faction_pair: int | None = None,
    ) -> dict[str, Any]:
        """Start a round-robin tournament or numeric ai.json parameter sweep (no Rust recompile needed)."""
        bar_root, _data, engine = direct.installation_info()
        return _status(direct.match_service.start_experiment(
            bar_root, engine, game, maps, game_minutes, game_limit, real_time_seconds, mode,
            [p.model_dump() for p in players],
            sweep=sweep.model_dump(exclude_none=True) if sweep else None,
            parallel_games=parallel_games,
            start_options=start_options.model_dump(exclude_none=True) if start_options else None,
            record_demo=record_demo,
            seed=seed,
            limit_mode=limit_mode,
            win_rate_step=win_rate_step,
            games_per_faction_pair=games_per_faction_pair,
        ))

    @register_tool(annotations=read_only)
    def preview_sweep_literal(
        project: str, profile: str, path: str, line: int, column: int, sha256: str,
    ) -> dict[str, Any]:
        """Validate a numeric sweep literal against a file revision and return its column span."""
        _proj, prof = direct.profile_path(project, profile)
        return studio_sweeps.preview_literal(prof, path, line, column, sha256)

    @register_tool(annotations=starts_work)
    def promote_sweep_candidate(experiment_id: str, candidate_id: str, name: str) -> dict[str, Any]:
        """Create a new workspace profile from an eligible candidate in a completed sweep."""
        with direct.write_lock:
            return direct.match_service.promote_experiment(experiment_id, candidate_id, name)

    @register_tool(annotations=read_only)
    def get_run_status(run_id: str | None = None) -> dict[str, Any]:
        """Check the current or most recent MatchService operation."""
        status = direct.match_service.status(experiment_details=False)
        if run_id is not None and status.get("id") != run_id:
            raise DirectMcpError("That run is no longer the current operation. Check saved match history.")
        return _status(status)

    @register_tool(annotations=read_only)
    def list_queue_games(run_id: str, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Page through games in the current or most recent test queue."""
        if offset < 0 or not 1 <= limit <= 100:
            raise DirectMcpError("Use a nonnegative offset and a limit from 1 to 100.")
        snapshot = direct.match_service.status(experiment_details=False)
        if snapshot.get("operation") != "match" or snapshot.get("id") != run_id:
            raise DirectMcpError("The requested queue is no longer current. Use list_matches for saved results.")
        games = snapshot["games"]
        end = offset + limit
        fields = (
            "game_index", "batch_id", "batch_game", "batch_size", "game", "map", "players",
            "state", "elapsed_seconds", "winner_side", "summary", "logs",
        )
        return {
            "id": run_id,
            "games": [{k: g[k] for k in fields if k in g} for g in games[offset:end]],
            "total_games": len(games),
            "next_offset": end if end < len(games) else None,
        }

    @register_tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    ))
    def set_parallel_games(parallel_games: int) -> dict[str, Any]:
        """Set the concurrent headless game limit (0 pauses new dispatches)."""
        return _status(direct.match_service.set_parallel_games(parallel_games))

    @register_tool(annotations=changes_state)
    def set_experiment_paused(experiment_id: str, paused: bool) -> dict[str, Any]:
        """Pause or resume an active experiment after in-flight games."""
        return _status(direct.match_service.pause_experiment(paused, experiment_id))

    @register_tool(annotations=changes_state)
    def cancel_match_game(run_id: str, game_index: int) -> dict[str, Any]:
        """Cancel one queued or running game by queue ID and 1-based game_index."""
        return _status(direct.match_service.cancel_game(run_id, game_index))

    @register_tool(annotations=changes_state)
    def cancel_run(run_id: str) -> dict[str, Any]:
        """Cancel an active match queue, experiment, or content scan."""
        return _status(direct.match_service.cancel(run_id))

    @register_tool(annotations=read_only)
    def list_matches(
        offset: int = 0, limit: int = 20, project: str | None = None,
        profile: str | None = None, map_name: str | None = None, checkpoint: str | None = None,
    ) -> dict[str, Any]:
        """List saved matches and their run directory IDs."""
        return direct.match_service.history(
            offset=offset, limit=limit, project=project, profile=profile,
            map_name=map_name, checkpoint=checkpoint,
        )

    @register_tool(annotations=read_only)
    def read_match_log(
        run_id: str, file: Literal["infolog.txt", "stdout.txt", "result.json"], offset: int = 0,
    ) -> dict[str, Any]:
        """Read a bounded page of a match artifact by run ID and byte offset."""
        return direct.match_service.read_log(run_id, file, offset)

    @register_tool(annotations=changes_state)
    def prune_match_history(max_keep: int = 6) -> dict[str, Any]:
        """Prune Studio match history and orphan match/smoke directories to at most max_keep newest runs."""
        if max_keep < 0:
            raise DirectMcpError("max_keep must be >= 0.")
        st = direct.match_service.status(experiment_details=False)
        if st.get("state") in ("running", "cancelling"):
            raise DirectMcpError(f"Refusing to prune while MatchService is {st.get('state')}.")
        matches_dir = direct.repo / "data" / "studio-matches" / "matches"
        hist_path = matches_dir / "history.json"
        deleted_entries: list[str] = []
        if hist_path.is_file():
            data = json.loads(hist_path.read_text(encoding="utf-8"))
            entries = sorted(
                list(data.get("entries") or []),
                key=lambda e: str(e.get("timestamp") or ""),
                reverse=True,
            )
            for entry in entries[max_keep:]:
                eid = entry.get("id")
                if eid:
                    direct.match_service.delete_history(eid)
                    deleted_entries.append(eid)
        keep_dirs: set[str] = set()
        if hist_path.is_file():
            data = json.loads(hist_path.read_text(encoding="utf-8"))
            for entry in (data.get("entries") or []):
                for key in ("run_dir", "smoke_run_dir"):
                    rd = entry.get(key)
                    if isinstance(rd, str) and rd:
                        keep_dirs.add(rd)
        orphan_deleted: list[str] = []
        if matches_dir.is_dir():
            run_dirs = [
                d for d in matches_dir.iterdir()
                if d.is_dir() and not projects._is_link(d) and (d.name.startswith("match-") or d.name.startswith("smoke-"))
            ]
            match_dirs = sorted(
                [d for d in run_dirs if d.name.startswith("match-")],
                key=lambda d: d.stat().st_mtime,
                reverse=True,
            )
            allowed = {d.name for d in match_dirs[:max_keep]} | {n for n in keep_dirs if n.startswith("match-")}
            if len(allowed) > max_keep:
                allowed = {d.name for d in match_dirs[:max_keep]}
            for d in run_dirs:
                if d.name.startswith("match-") and d.name not in allowed:
                    shutil.rmtree(d, ignore_errors=True)
                    orphan_deleted.append(d.name)
                elif d.name.startswith("smoke-") and d.name not in keep_dirs:
                    shutil.rmtree(d, ignore_errors=True)
                    orphan_deleted.append(d.name)
        remaining = sorted(
            d.name for d in matches_dir.iterdir()
            if d.is_dir() and d.name.startswith("match-")
        ) if matches_dir.is_dir() else []
        return {
            "deleted_history_entries": len(deleted_entries),
            "deleted_orphan_dirs": len(orphan_deleted),
            "remaining_match_dirs": len(remaining),
            "remaining": remaining,
        }

    # --- Replay & Forensic Analysis ---

    @register_tool(annotations=read_only)
    def list_replays(
        source: Literal["replays", "matches", "both"] = "both",
        query: str = "",
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = "",
        map_name: str = "",
        project: str | None = None,
        profile: str | None = None,
        has_demo_only: bool = False,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List local BAR .sdfz replays and/or Studio headless matches with unified filtering."""
        return replay_analysis.list_replays(
            direct.repo, direct.bar_root_for_analysis(), source=source, offset=offset, limit=limit,
            query=query, mode=mode, map_name=map_name, project=project, profile=profile,
            has_demo_only=has_demo_only,
        )

    @register_tool(annotations=read_only)
    def summarize_replays(
        source: Literal["replays", "matches", "both"] = "both",
        experiment_id: str | None = None,
        run_ids: list[str] | None = None,
        replay_files: list[str] | None = None,
        project: str | None = None,
        profile: str | None = None,
        map_name: str | None = None,
        query: str = "",
        mode: Literal["", "pvp", "vs-ai", "ai-vs-ai"] = "",
        faction: str | None = None,
        focus: str | None = None,
        min_seconds: float | None = None,
        max_seconds: float | None = None,
        checkpoints: list[int] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Summarize up to 200 replays/matches into win rates, checkpoint eco/damage curves, win/loss splits, and outliers."""
        kwargs: dict[str, Any] = {
            "source": source, "experiment_id": experiment_id, "run_ids": run_ids,
            "replay_files": replay_files, "project": project, "profile": profile,
            "map_name": map_name, "query": query, "mode": mode, "faction": faction,
            "focus": focus, "min_seconds": min_seconds, "max_seconds": max_seconds, "limit": limit,
        }
        if checkpoints is not None:
            kwargs["checkpoints"] = checkpoints
        return replay_analysis.summarize_replays(direct.repo, direct.bar_root_for_analysis(), **kwargs)

    @register_tool(annotations=read_only)
    def compare_replay_cohorts(
        cohort_a: CohortSpec,
        cohort_b: CohortSpec,
        checkpoints: list[int] | None = None,
    ) -> dict[str, Any]:
        """Compare two replay/match cohorts side-by-side (win rates, checkpoint curves, and B-minus-A deltas)."""
        kwargs: dict[str, Any] = {}
        if checkpoints is not None:
            kwargs["checkpoints"] = checkpoints
        return replay_analysis.compare_cohorts(
            direct.repo, direct.bar_root_for_analysis(),
            cohort_a=cohort_a.model_dump(exclude_none=True),
            cohort_b=cohort_b.model_dump(exclude_none=True),
            **kwargs,
        )

    @register_tool(annotations=read_only)
    def analyze_match_timeline(
        run_id: str | None = None,
        replay_file: str | None = None,
        interval_seconds: int = 60,
        include_diagnostics: bool = True,
    ) -> dict[str, Any]:
        """Extract downsampled eco/combat timeline, ratios, and turning points for one match or .sdfz replay."""
        return replay_analysis.analyze_timeline(
            direct.repo, direct.bar_root_for_analysis(), run_id=run_id, replay_file=replay_file,
            interval_seconds=interval_seconds, include_diagnostics=include_diagnostics,
        )

    @register_tool(annotations=read_only)
    def search_match_logs(
        run_ids: list[str] | None = None,
        experiment_id: str | None = None,
        project: str | None = None,
        profile: str | None = None,
        map_name: str | None = None,
        pattern: str | None = None,
        preset: Literal["ai_errors", "ai_events", "tactical", "engine_errors", "gameover"] | None = None,
        ignore_case: bool = True,
        context_lines: int = 0,
        max_runs: int = 50,
        max_matches_per_run: int = 20,
        dedupe: bool = True,
    ) -> dict[str, Any]:
        """Search and deduplicate lines across up to 50 Studio infolog.txt files using presets or regex."""
        return replay_analysis.search_match_logs(
            direct.repo, run_ids=run_ids, experiment_id=experiment_id, project=project,
            profile=profile, map_name=map_name, pattern=pattern, preset=preset,
            ignore_case=ignore_case, context_lines=context_lines, max_runs=max_runs,
            max_matches_per_run=max_matches_per_run, dedupe=dedupe,
        )

    @register_tool(annotations=read_only)
    def audit_match(run_id: str) -> dict[str, Any]:
        """Run the structured match health audit on a Studio headless match run ID."""
        return replay_analysis.audit_match_health(direct.repo, run_id=run_id)

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parent.parent),
        help="path to the BAR AI Studio repository root",
    )
    parser.add_argument(
        "--bar-root",
        default=None,
        help="optional BAR installation root (defaults to data/settings.json)",
    )
    args = parser.parse_args()
    try:
        import mcp.server.fastmcp
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        parser.exit(1, "Install the MCP dependency with python -m pip install -r requirements-mcp.txt.\n")
    create_server(args.repo, args.bar_root).run(transport="stdio")


if __name__ == "__main__":
    main()

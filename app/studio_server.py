"""Loopback-only HTTP backend for the web-based AI editor."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from . import (
    cpp_workspace, discovery, game_sources, installation, legacy_native, map_bench, match_presets, native_build,
    native_runtime, profile_exchange, profile_text, project_archive, project_history, projects,
    replay_analysis, rust_build, rust_workspace, unit_icons,
)
from .headless import MatchError
from .settings import (Settings, SettingsError, load_settings, load_studio_preferences, save_settings,
                       save_studio_preferences)
from .studio_matches import MatchService
from .studio_replays import ReplayHistory
from .studio_runtime import RuntimeBuilds, describe
from .telemetry_traces import LiveTraceManager, TraceCatalog, TracePathError, load_trace, normalize_ai_slug

APP_ROOT = Path(__file__).resolve().parent.parent
PROJECTS_ROOT = APP_ROOT / "projects"
SETTINGS_PATH = APP_ROOT / "data" / "settings.json"
STUDIO_ROOT = APP_ROOT / "web" / "studio"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
# JSON escape sequences can occupy six bytes per decoded byte. Leave room for
# each file's path, digest, and JSON fields as well as the profile envelope.
MAX_SAVE_REQUEST_BYTES = (
    6 * projects.MAX_WORKSPACE_BYTES
    + (6 * projects.MAX_WORKSPACE_PATH + 256) * projects.MAX_WORKSPACE_ENTRIES
    + 4096
)
CLIENT_HEARTBEAT_TIMEOUT = 120
CLIENT_SHUTDOWN_DELAY = 5


class StudioServer(ThreadingHTTPServer):
    """HTTP server configuration and per-process API token."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        projects_root: Path = PROJECTS_ROOT,
        settings_path: Path = SETTINGS_PATH,
        studio_root: Path = STUDIO_ROOT,
        telemetry_trace_roots: dict[str, Path] | None = None,
        telemetry_live_dir: Path | None = None,
    ) -> None:
        if address[0] != "127.0.0.1":
            raise ValueError("The studio server must bind to 127.0.0.1.")
        self.projects_root = projects_root
        self.settings_path = settings_path
        self.studio_root = studio_root
        self.match_service = MatchService(APP_ROOT, projects_root=projects_root)
        self.replay_history = ReplayHistory()
        self.telemetry_traces = TraceCatalog(APP_ROOT, roots=telemetry_trace_roots)
        self.telemetry_live = LiveTraceManager(live_dir=telemetry_live_dir)
        self.write_lock = threading.RLock()
        self.runtime_builds = RuntimeBuilds(
            settings_path.parent / "native-builds", projects_root.resolve(), self.write_lock,
        )
        self.session_token = secrets.token_urlsafe(32)
        self._client_lock = threading.Lock()
        self._clients: dict[str, float] = {}
        self._has_connected_client = False
        self._active_requests = 0
        self._shutdown_started = False
        self._client_expiry_timer: threading.Timer | None = None
        self._shutdown_timer: threading.Timer | None = None
        super().__init__(address, StudioRequestHandler)

    def register_client(self, client_id: str) -> None:
        with self._client_lock:
            now = time.monotonic()
            self._expire_stale_clients_locked(now)
            self._clients[client_id] = now
            self._has_connected_client = True
            self._cancel_timer_locked("_shutdown_timer")
            self._schedule_client_expiry_locked()

    def close_client(self, client_id: str) -> None:
        with self._client_lock:
            self._expire_stale_clients_locked(time.monotonic())
            self._clients.pop(client_id, None)
            if self._clients:
                self._schedule_client_expiry_locked()
            else:
                self._cancel_timer_locked("_client_expiry_timer")
                if self._has_connected_client:
                    self._schedule_shutdown_locked()

    def begin_request(self) -> bool:
        with self._client_lock:
            if self._shutdown_started:
                return False
            self._active_requests += 1
            return True

    def end_request(self) -> None:
        with self._client_lock:
            self._active_requests -= 1

    def _expire_clients(self) -> None:
        with self._client_lock:
            self._client_expiry_timer = None
            self._expire_stale_clients_locked(time.monotonic())
            if self._clients:
                self._schedule_client_expiry_locked()
            elif self._has_connected_client:
                self._schedule_shutdown_locked()

    def _shutdown_if_idle(self) -> None:
        with self._client_lock:
            if self._shutdown_started:
                return
            self._shutdown_timer = None
            self._expire_stale_clients_locked(time.monotonic())
            if self._clients:
                self._schedule_client_expiry_locked()
                return
            if self._active_requests or self.match_service.is_busy():
                self._schedule_shutdown_locked()
                return
            self._shutdown_started = True
        self.shutdown()

    def _expire_stale_clients_locked(self, now: float) -> None:
        expired = [
            client_id for client_id, last_seen in self._clients.items()
            if now - last_seen >= CLIENT_HEARTBEAT_TIMEOUT
        ]
        for client_id in expired:
            del self._clients[client_id]

    def _schedule_client_expiry_locked(self) -> None:
        self._cancel_timer_locked("_client_expiry_timer")
        timer = threading.Timer(CLIENT_HEARTBEAT_TIMEOUT, self._expire_clients)
        timer.daemon = True
        self._client_expiry_timer = timer
        timer.start()

    def _schedule_shutdown_locked(self) -> None:
        self._cancel_timer_locked("_shutdown_timer")
        timer = threading.Timer(CLIENT_SHUTDOWN_DELAY, self._shutdown_if_idle)
        timer.daemon = True
        self._shutdown_timer = timer
        timer.start()

    def _cancel_timer_locked(self, name: str) -> None:
        timer = getattr(self, name)
        if timer is not None:
            timer.cancel()
            setattr(self, name, None)

    def server_close(self) -> None:
        with self._client_lock:
            self._shutdown_started = True
            self._cancel_timer_locked("_client_expiry_timer")
            self._cancel_timer_locked("_shutdown_timer")
        try:
            self.telemetry_live.close_all()
            if not self.runtime_builds.shutdown():
                print("The native build did not finish shutting down. Check its build log.", file=sys.stderr)
            if not self.match_service.shutdown():
                print("Studio engine workers did not finish before the shutdown deadline.", file=sys.stderr)
        finally:
            super().server_close()

    def handle_error(self, request: object, client_address: object) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class ConfirmationRequired(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class StudioRequestHandler(BaseHTTPRequestHandler):
    server: StudioServer
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._handle_live_request(self._get)

    def do_POST(self) -> None:
        self._handle_live_request(self._post)

    def _handle_live_request(self, handle: Callable[[], None]) -> None:
        if not self.server.begin_request():
            self.close_connection = True
            return self._error(503, "Studio is shutting down.")
        try:
            handle()
        finally:
            self.server.end_request()

    def _get(self) -> None:
        if not self._valid_host_origin():
            return self._error(403, "Invalid request origin.")
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path.startswith("/api/"):
            if not self._authorized():
                return self._error(401, "A valid workshop token is required.")
            self._touch_client()
            if parsed.path == "/api/projects" and not parsed.query:
                try:
                    issues: list[dict[str, str]] = []
                    entries = self._state_projects(issues, initialize_history=False)
                    return self._json(200, {"projects": entries, "project_issues": issues})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/settings" and not parsed.query:
                try:
                    return self._json(200, {"settings": self._settings()})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/state" and not parsed.query:
                try:
                    default_bar_root = discovery.default_root()
                    issues: list[dict[str, str]] = []
                    return self._json(200, {
                        "projects": self._state_projects(issues),
                        "project_issues": issues,
                        "settings": self._settings(),
                        "preferences": load_studio_preferences(self._preferences_path()),
                        "game_capacity": self.server.match_service.capacity(),
                        "default_bar_root": str(default_bar_root) if default_bar_root is not None else None,
                    })
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/match/status" and parsed.query in ("", "experiment_details=0"):
                try:
                    status = (self.server.match_service.status(experiment_details=False) if parsed.query
                              else self.server.match_service.status())
                    return self._json(200, status)
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/match/logs":
                try:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True,
                                                  strict_parsing=True, max_num_fields=3)
                    if (not {"run_id", "file"} <= set(query) <= {"run_id", "file", "offset"}
                            or any(len(values) != 1 for values in query.values())):
                        raise ValueError("Provide a run ID, a log file, and an optional byte offset.")
                    offset = query.get("offset", ["0"])[0]
                    if not re.fullmatch(r"[0-9]{1,19}", offset):
                        raise ValueError("Invalid log byte offset.")
                    result = self.server.match_service.read_log(query["run_id"][0], query["file"][0], int(offset))
                    return self._json(200, result)
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/experiment/history":
                try:
                    if parsed.query:
                        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if "id" in query and len(query["id"]) == 1:
                            experiment_id = query.pop("id")[0]
                            if not query:
                                return self._json(200, {"experiment": self.server.match_service.experiment_details(experiment_id)})
                            offset, limit = self._page_values(query)
                            return self._json(200, self.server.match_service.experiment_details_page(
                                experiment_id, offset=offset, limit=limit,
                            ))
                        offset, limit = self._page_values(query)
                        return self._json(200, self.server.match_service.experiment_history_page(offset=offset, limit=limit))
                    return self._json(200, {"experiments": self.server.match_service.experiment_history()})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/telemetry/traces":
                try:
                    slugs = self._telemetry_project_slugs(parsed.query)
                    return self._json(200, {"traces": self.server.telemetry_traces.list_traces(prefixes=slugs)})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/telemetry/trace/load":
                try:
                    fields = self._query_fields(parsed.query, "id")
                    path = self.server.telemetry_traces.resolve(fields["id"])
                    return self._json(200, {"id": fields["id"], "trace": load_trace(path)})
                except FileNotFoundError as error:
                    return self._error(404, str(error))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/map-bench/maps":
                try:
                    fields = self._query_fields(parsed.query, "project")
                    project_dir = self._project(fields["project"])
                    configured = load_settings(self.server.settings_path)
                    cached = None
                    installed_ready = False
                    if configured is not None:
                        try:
                            cached = self.server.match_service.cached_content(configured.bar_root, configured.engine)
                        except (MatchError, OSError):
                            cached = None
                        try:
                            st = self._install_status(project_dir.name)
                            installed_ready = bool(st.get("installed"))
                        except Exception:
                            installed_ready = False
                    return self._json(200, map_bench.list_maps(
                        self.server.settings_path.parent,
                        project_dir,
                        cached,
                        bar_configured=configured is not None,
                        installed_ready=installed_ready,
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/map-bench/assets":
                try:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                    if not {"map"} <= set(query) <= {"map", "force"} or any(len(v) != 1 for v in query.values()):
                        raise ValueError("Provide map name and optional force flag.")
                    map_name = self._string(query["map"][0], "map")
                    force = query.get("force", ["0"])[0] in {"1", "true"}
                    configured = load_settings(self.server.settings_path)
                    if configured is None:
                        raise map_bench.MapBenchError("Configure your BAR installation in Test match first.")
                    assets = map_bench.ensure_map_assets(
                        self.server.settings_path.parent,
                        self.server.match_service.local_data,
                        configured.bar_root,
                        configured.engine,
                        map_name,
                        force=force,
                    )
                    encoded_map = urllib.parse.quote(map_name, safe="")
                    return self._json(200, {
                        **assets,
                        "minimap_url": f"/api/map-bench/image?map={encoded_map}&kind=minimap",
                        "heightmap_url": f"/api/map-bench/image?map={encoded_map}&kind=heightmap",
                    })
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/map-bench/image":
                try:
                    fields = self._query_fields(parsed.query, "map", "kind")
                    image = map_bench.read_map_image(
                        self.server.settings_path.parent, fields["map"], fields["kind"],
                    )
                    return self._send(200, image, "image/png")
                except FileNotFoundError as error:
                    return self._error(404, str(error))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/map-bench/survey":
                try:
                    fields = self._query_fields(parsed.query, "project", "map")
                    project_dir = self._project(fields["project"])
                    dll_sha = map_bench.current_project_dll_sha256(project_dir)
                    return self._json(200, map_bench.load_cached_survey(
                        self.server.settings_path.parent, fields["map"], dll_sha,
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/map-bench/annotations":
                try:
                    fields = self._query_fields(parsed.query, "project", "map")
                    project_dir = self._project(fields["project"])
                    return self._json(200, map_bench.load_annotations(project_dir, fields["map"]))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/telemetry/live/instances":
                try:
                    slugs = self._telemetry_project_slugs(parsed.query)
                    all_instances = self.server.telemetry_live.list_instances()
                    if slugs is not None:
                        instances = [
                            item for item in all_instances
                            if (
                                normalize_ai_slug(str(item.get("ai") or "").strip())
                                if str(item.get("ai") or "").strip()
                                else normalize_ai_slug(str(item.get("profile") or "").split("/", 1)[0])
                                if "/" in str(item.get("profile") or "")
                                else "telemetry"
                            ) in slugs
                        ]
                    else:
                        instances = all_instances
                    all_online_count = sum(1 for item in all_instances if item.get("reachable"))
                    return self._json(200, {
                        "instances": instances,
                        "live_dir": str(self.server.telemetry_live.live_dir()),
                        "all_online_count": all_online_count,
                    })
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/telemetry/live/poll":
                try:
                    query = (
                        urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if parsed.query else {}
                    )
                    if set(query) - {"session", "since"} or "session" not in query or any(len(v) != 1 for v in query.values()):
                        raise ValueError("Supply session and optional integer since.")
                    session_id = query["session"][0]
                    since = 0
                    if "since" in query:
                        raw_since = query["since"][0]
                        if not raw_since.isdecimal():
                            raise ValueError("since must be a non-negative integer.")
                        since = int(raw_since)
                    return self._json(200, self.server.telemetry_live.poll(session_id, since))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path in {"/api/replays", "/api/replays/details"}:
                try:
                    root = self._bar_root()
                    if parsed.path == "/api/replays/details":
                        fields = self._query_fields(parsed.query, "file")
                        return self._json(200, {"game": self.server.replay_history.details(root, fields["file"])})
                    query = (
                        urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if parsed.query else {}
                    )
                    filters = {}
                    for field in ("query", "mode"):
                        value = query.pop(field, [""])
                        if len(value) != 1:
                            raise ValueError("Supply one value for each filter.")
                        filters[field] = value[0]
                    offset, limit = self._page_values(query)
                    return self._json(200, self.server.replay_history.page(root, offset=offset, limit=limit, **filters))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/analysis/replays":
                try:
                    query = (
                        urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if parsed.query else {}
                    )
                    allowed = {"source", "query", "mode", "map", "project", "profile", "has_demo_only", "offset", "limit"}
                    if not set(query) <= allowed or any(len(values) != 1 for values in query.values()):
                        raise ValueError("Unsupported or duplicate replay analysis filter parameter.")
                    page_query = {k: query.pop(k) for k in ("offset", "limit") if k in query}
                    offset, limit = self._page_values(page_query)
                    has_demo_raw = query.get("has_demo_only", ["0"])[0]
                    if has_demo_raw not in {"0", "1", "false", "true"}:
                        raise ValueError("has_demo_only must be boolean.")
                    return self._json(200, replay_analysis.list_replays(
                        self.server.match_service.root,
                        self._bar_root(),
                        source=query.get("source", ["both"])[0],
                        offset=offset,
                        limit=limit,
                        query=query.get("query", [""])[0],
                        mode=query.get("mode", [""])[0],
                        map_name=query.get("map", [""])[0],
                        project=query["project"][0] or None if "project" in query else None,
                        profile=query["profile"][0] or None if "profile" in query else None,
                        has_demo_only=has_demo_raw in {"1", "true"},
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/analysis/timeline":
                try:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                    allowed = {"run_id", "file", "interval_seconds", "include_diagnostics"}
                    if not set(query) <= allowed or any(len(values) != 1 for values in query.values()):
                        raise ValueError("Unsupported or duplicate timeline query parameter.")
                    interval_raw = query.get("interval_seconds", ["60"])[0]
                    if not re.fullmatch(r"[0-9]{1,4}", interval_raw):
                        raise ValueError("interval_seconds must be an integer.")
                    diag_raw = query.get("include_diagnostics", ["1"])[0]
                    if diag_raw not in {"0", "1", "false", "true"}:
                        raise ValueError("include_diagnostics must be boolean.")
                    return self._json(200, replay_analysis.analyze_timeline(
                        self.server.match_service.root,
                        self._bar_root(),
                        run_id=query["run_id"][0] if "run_id" in query else None,
                        replay_file=query["file"][0] if "file" in query else None,
                        interval_seconds=int(interval_raw),
                        include_diagnostics=diag_raw in {"1", "true"},
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/analysis/audit":
                try:
                    query = self._query_fields(parsed.query, "run_id")
                    return self._json(200, replay_analysis.audit_match_health(
                        self.server.match_service.root,
                        run_id=query["run_id"],
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/match/presets" and not parsed.query:
                return self._json(200, {"presets": match_presets.list_match_presets()})
            if parsed.path == "/api/match/history":
                try:
                    query = (
                        urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                        if parsed.query else {}
                    )
                    allowed = {"project", "profile", "map", "checkpoint", "limit", "offset"}
                    if not set(query) <= allowed or any(len(values) != 1 for values in query.values()):
                        raise ValueError("Unsupported or duplicate history query parameter.")
                    limit = 100
                    if "limit" in query:
                        raw_limit = query["limit"][0]
                        if not raw_limit.isdecimal():
                            raise ValueError("limit must be a positive integer.")
                        limit = int(raw_limit)
                    paging = {}
                    if "offset" in query:
                        paging = {"offset": self._page_values({"offset": query["offset"]})[0]}
                    result = self.server.match_service.history(
                        project=query["project"][0] or None if "project" in query else None,
                        profile=query["profile"][0] or None if "profile" in query else None,
                        map_name=query["map"][0] or None if "map" in query else None,
                        checkpoint=query["checkpoint"][0] or None if "checkpoint" in query else None,
                        limit=limit, **paging,
                    )
                    return self._json(200, result if paging else {"history": result})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/install-status":
                try:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                    if set(query) != {"project"} or any(len(values) != 1 for values in query.values()):
                        raise ValueError("project query value is required exactly once.")
                    return self._json(200, self._install_status(query["project"][0]))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/catalog/latest" and not parsed.query:
                try:
                    return self._json(200, {"catalog": self.server.match_service.latest_catalog()})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/unit-icons" and not parsed.query:
                try:
                    return self._json(200, unit_icons.icon_status(
                        load_settings(self.server.settings_path), catalog_game=self._unit_icon_catalog_game(),
                    ))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path.startswith("/api/unit-icon/") and not parsed.query:
                try:
                    unit_id = parsed.path.removeprefix("/api/unit-icon/")
                    image = unit_icons.read_icon(
                        load_settings(self.server.settings_path), unit_id, catalog_game=self._unit_icon_catalog_game(),
                    )
                    if image is None:
                        return self._error(404, "Unit icon not found.")
                    return self._send(200, image, "image/png")
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path == "/api/profile":
                try:
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                    if (not {"project", "profile"} <= query.keys() <= {"project", "profile", "path", "metadata"}
                            or any(len(values) != 1 for values in query.values())
                            or ("metadata" in query and query["metadata"] != ["1"])):
                        raise ValueError("Provide one project and profile, an optional file path, and optional metadata=1.")
                    with self.server.write_lock:
                        files = self._profile({
                            "project": query["project"][0],
                            "profile": query["profile"][0],
                        }, file_path=query.get("path", [None])[0], metadata_only="metadata" in query)
                    return self._json(200, {"files": files})
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path in {"/api/runtime", "/api/runtime/file", "/api/runtime/job", "/api/runtime/log"}:
                try:
                    return self._runtime_get(parsed.path, parsed.query)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path in {"/api/cpp", "/api/cpp/selected"}:
                try:
                    return self._json(200, self._cpp_get(parsed.query, selected=parsed.path.endswith("/selected")))
                except Exception as error:
                    return self._handle_error(error)
            if parsed.path in {"/api/project/export", "/api/profile/export"}:
                try:
                    is_profile = parsed.path == "/api/profile/export"
                    fields = ("project", "profile") if is_profile else ("project",)
                    query = self._query_fields(parsed.query, *fields)
                    with tempfile.TemporaryFile() as archive:
                        with self.server.write_lock:
                            project = self._project(query["project"])
                            if is_profile:
                                profile = projects._profile_path(project, query["profile"])
                                profile_exchange.write_archive(profile, archive)
                                filename = f"{profile.name}.profile.zip"
                            else:
                                project_archive.write(project, archive)
                                filename = f"{project.name}.zip"
                        size = archive.tell()
                        archive.seek(0)
                        self._send_headers(200, size, "application/zip", filename=filename)
                        shutil.copyfileobj(archive, self.wfile)
                    return
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as error:
                    return self._handle_error(error)
            else:
                return self._error(404, "Unknown API endpoint.")
        if parsed.query:
            return self._error(404, "Not found.")
        if parsed.path == "/mcp/session":
            if self.headers.get("Sec-Fetch-Site", "").casefold() not in ("", "same-origin"):
                return self._error(403, "Session bootstrap is same-origin only.")
            return self._json(200, {"version": 1, "token": self.server.session_token})
        if parsed.path == "/session.js":
            if self.headers.get("Sec-Fetch-Site", "").casefold() == "cross-site":
                return self._error(403, "Session bootstrap is same-origin only.")
            origin = f"http://127.0.0.1:{self.server.server_port}"
            body = (
                "if (location.origin === "
                + json.dumps(origin)
                + ") window.WORKSHOP_TOKEN = "
                + json.dumps(self.server.session_token)
                + ";\n"
            ).encode("utf-8")
            return self._send(200, body, "application/javascript; charset=utf-8")
        if parsed.path in ("", "/"):
            relative = "index.html"
        else:
            relative = urllib.parse.unquote(parsed.path.lstrip("/"))
        if not relative or "\\" in relative or "\x00" in relative or _is_link(self.server.studio_root):
            return self._error(404, "Not found.")
        requested = PurePosixPath(relative)
        if requested.is_absolute() or any(part in ("", ".", "..") for part in requested.parts):
            return self._error(404, "Not found.")
        try:
            root = self.server.studio_root.resolve(strict=True)
            path = root.joinpath(*requested.parts)
            if self._path_has_link(root, path):
                return self._error(404, "Not found.")
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root) or not resolved.is_file():
                return self._error(404, "Not found.")
            body = resolved.read_bytes()
        except (OSError, RuntimeError, ValueError):
            return self._error(404, "Not found.")
        content_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self._send(200, body, content_type)

    def _post(self) -> None:
        if not self._valid_host_origin():
            return self._error(403, "Invalid request origin.")
        if not self._authorized():
            return self._error(401, "A valid workshop token is required.")
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path != "/api/client/close":
            self._touch_client()
        if parsed.path == "/api/profile/import":
            try:
                return self._json(200, self._import_profile(parsed.query))
            except Exception as error:
                return self._handle_error(error)
        if parsed.path == "/api/runtime/attach":
            try:
                return self._json(200, self._runtime_attach(parsed.query))
            except Exception as error:
                self.close_connection = True
                return self._handle_error(error)
        if parsed.query or parsed.path not in {
            "/api/client/heartbeat", "/api/client/close",
            "/api/save", "/api/clone", "/api/clone-project", "/api/sources",
            "/api/create-project", "/api/inspect", "/api/history", "/api/history/checkpoint", "/api/history/restore",
            "/api/history/diff",
            "/api/project/manage", "/api/project/migrate-native", "/api/project/import",
            "/api/profile/merge-preview", "/api/profile/merge",
            "/api/runtime", "/api/runtime/job", "/api/cpp", "/api/cpp/selected",
            "/api/preferences",
            "/api/install", "/api/remove", "/api/installations/managed", "/api/installations/pin", "/api/settings",
            "/api/match/cache", "/api/match/scan",
            "/api/catalog/start", "/api/catalog/cancel",
            "/api/match/start", "/api/match/cancel", "/api/match/cancel-game", "/api/match/replay/copy",
            "/api/match/parallel", "/api/match/history/delete",
            "/api/experiment/literal",
            "/api/experiment/start", "/api/experiment/pause", "/api/experiment/promote",
            "/api/experiment/delete",
            "/api/analysis/summarize", "/api/analysis/compare", "/api/analysis/search-logs",
            "/api/telemetry/live/connect", "/api/telemetry/live/disconnect", "/api/telemetry/live/save",
            "/api/telemetry/trace/delete",
            "/api/map-bench/survey", "/api/map-bench/annotations",
        }:
            return self._error(404, "Unknown API endpoint.")
        try:
            if parsed.path == "/api/project/import":
                return self._json(200, self._import_project())
            limit = MAX_REQUEST_BYTES
            if parsed.path == "/api/save":
                limit = MAX_SAVE_REQUEST_BYTES
            elif parsed.path == "/api/cpp/selected":
                limit = 6 * projects.MAX_WORKSPACE_FILE_BYTES + 4096
            payload = self._read_json(
                allow_empty=parsed.path == "/api/match/cancel",
                limit=limit,
            )
            if parsed.path in {"/api/cpp", "/api/cpp/selected"}:
                if payload.get("action") == "build":
                    with self.server.write_lock:
                        self._require_fields(payload, ("project", "action"))
                        project = self._cpp_target(payload, selected=parsed.path.endswith("/selected"))
                        language, _ = self._native_workspace(project)
                    requirements = (
                        rust_build.prerequisites() if language == "rust" else native_build.prerequisites()
                    )
                    if not requirements["ready"]:
                        raise ValueError(requirements["message"])
                with self.server.write_lock:
                    result = self._cpp_post(payload, selected=parsed.path.endswith("/selected"))
                return self._json(200, result)
            if parsed.path in {"/api/runtime", "/api/runtime/job"}:
                with self.server.write_lock:
                    if parsed.path == "/api/runtime/job":
                        self._require_fields(payload, ("id",))
                        if set(payload) != {"id"}:
                            raise ValueError("Supply the ID of the native build to cancel.")
                        job = self.server.runtime_builds.cancel(self._string(payload["id"], "id"))
                        return self._json(200, {"build": job})
                    return self._json(200, self._runtime_action(payload))
            if parsed.path == "/api/telemetry/live/connect":
                self._require_fields(payload, ("port",))
                if set(payload) != {"port"}:
                    raise ValueError("Supply only the loopback port.")
                return self._json(200, self.server.telemetry_live.connect(payload["port"]))
            if parsed.path == "/api/telemetry/live/disconnect":
                self._require_fields(payload, ("session_id",))
                if set(payload) != {"session_id"}:
                    raise ValueError("Supply only session_id.")
                self.server.telemetry_live.disconnect(self._string(payload["session_id"], "session_id"))
                return self._json(200, {"ok": True})
            if parsed.path == "/api/telemetry/live/save":
                self._require_fields(payload, ("session_id",))
                if set(payload) != {"session_id"}:
                    raise ValueError("Supply only session_id.")
                target_dir = (
                    self.server.telemetry_traces.roots.get("telemetry-traces")
                    or next(iter(self.server.telemetry_traces.roots.values()))
                )
                return self._json(200, self.server.telemetry_live.save_session(self._string(payload["session_id"], "session_id"), target_dir))
            if parsed.path == "/api/telemetry/trace/delete":
                active_dirs = self.server.match_service.active_run_directories()
                with self.server.write_lock:
                    if set(payload) == {"id"}:
                        trace_id = self._string(payload["id"], "id")
                        try:
                            return self._json(200, self.server.telemetry_traces.delete_trace(
                                trace_id, protected_dirs=active_dirs,
                            ))
                        except FileNotFoundError as error:
                            return self._error(404, str(error))
                        except TracePathError as error:
                            return self._error(400, str(error))
                    if payload.get("all") is True and set(payload) <= {"all", "project"}:
                        slugs: set[str] | None = None
                        if "project" in payload and payload["project"] is not None:
                            if not isinstance(payload["project"], str):
                                raise ValueError("project must be a string.")
                            project_key = payload["project"].strip()
                            if project_key:
                                slugs = self._telemetry_project_slugs_for_key(project_key)
                        return self._json(200, self.server.telemetry_traces.delete_traces(
                            prefixes=slugs, protected_dirs=active_dirs,
                        ))
                raise ValueError("Choose one trace ID or request deletion of all recorded traces.")
            if parsed.path in {"/api/client/heartbeat", "/api/client/close"}:
                self._require_fields(payload, ("client_id",))
                client_id = self._string(payload["client_id"], "client_id")
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", client_id):
                    raise ValueError("client_id has an invalid format.")
                if parsed.path == "/api/client/heartbeat":
                    self.server.register_client(client_id)
                else:
                    self.server.close_client(client_id)
                return self._json(200, {"ok": True})
            if parsed.path == "/api/profile":
                return self._json(200, {"files": self._profile(payload)})
            if parsed.path == "/api/save":
                with self.server.write_lock:
                    return self._json(200, {"files": self._save(payload)})
            if parsed.path == "/api/clone":
                self._require_fields(payload, ("project", "profile", "name"))
                project_key = self._string(payload["project"], "project")
                profile_key = self._string(payload["profile"], "profile")
                name = self._string(payload["name"], "name")
                project_dir = self._project(project_key)
                with self.server.write_lock:
                    created = projects.clone_profile(project_dir, name, profile_key)
                return self._json(200, {
                    "project": project_key,
                    "profile": created.name,
                    "state": {"projects": self._state_projects(), "settings": self._settings()},
                })
            if parsed.path == "/api/clone-project":
                with self.server.write_lock:
                    return self._json(200, self._clone_project(payload))
            if parsed.path == "/api/project/manage":
                with self.server.write_lock:
                    return self._json(200, self._manage_project(payload))
            if parsed.path == "/api/project/migrate-native":
                with self.server.write_lock:
                    return self._json(200, self._migrate_native(payload))
            if parsed.path in {"/api/profile/merge-preview", "/api/profile/merge"}:
                try:
                    with self.server.write_lock:
                        result = self._merge_profile(payload, save=parsed.path == "/api/profile/merge")
                except profile_exchange.StalePreview as error:
                    return self._error(409, str(error))
                return self._json(200, result)
            if parsed.path == "/api/preferences":
                with self.server.write_lock:
                    save_studio_preferences(self._preferences_path(), payload)
                return self._json(200, {"ok": True})
            if parsed.path == "/api/history/diff":
                self._require_fields(payload, ("project",))
                names_only = payload.get("names_only", False)
                if type(names_only) is not bool:
                    raise ValueError("names_only must be a boolean.")
                with self.server.write_lock:
                    project = self._project(self._string(payload["project"], "project"))
                    return self._json(200, project_history.diff(
                        project,
                        base=self._string(payload["base"], "base") if "base" in payload else "",
                        commit=self._string(payload["commit"], "commit") if "commit" in payload else "",
                        names_only=names_only,
                    ))
            if parsed.path in {"/api/history", "/api/history/checkpoint", "/api/history/restore"}:
                self._require_fields(payload, ("project",))
                with self.server.write_lock:
                    project = self._project(self._string(payload["project"], "project"))
                    project_history.ensure(project)
                    if parsed.path == "/api/history/checkpoint":
                        self._require_fields(payload, ("description",))
                        project_history.checkpoint(project, self._string(payload["description"], "description"))
                    elif parsed.path == "/api/history/restore":
                        self._require_fields(payload, ("commit", "confirm"))
                        if payload["confirm"] is not True:
                            raise ValueError("Confirm the project restore before proceeding.")
                        project_history.restore(project, self._string(payload["commit"], "commit"))
                    return self._json(200, {"checkpoints": project_history.list_checkpoints(project)})
            if parsed.path == "/api/sources":
                return self._json(200, self._sources(payload))
            if parsed.path == "/api/create-project":
                with self.server.write_lock:
                    return self._json(200, self._create_project(payload))
            if parsed.path == "/api/inspect":
                return self._json(200, self._inspect(payload))
            if parsed.path == "/api/installations/managed":
                self._require_fields(payload, ("bar_root",))
                root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
                with self.server.write_lock:
                    found = discovery.discover(root)
                    entries, issues = installation.list_managed(
                        found.data, found.engines, projects_root=self.server.projects_root,
                    )
                return self._json(200, {"installations": entries, "issues": issues})
            if parsed.path == "/api/installations/pin":
                self._require_fields(payload, ("project", "bar_root", "engine", "version", "pinned"))
                if set(payload) != {"project", "bar_root", "engine", "version", "pinned"}:
                    raise ValueError("Supply project, bar_root, engine, version, and pinned.")
                short_name = self._string(payload["project"], "project")
                bar_root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
                engine = self._string(payload["engine"], "engine")
                version = self._string(payload["version"], "version")
                pinned = payload["pinned"]
                if not isinstance(pinned, bool):
                    raise ValueError("pinned must be a boolean.")
                with self.server.write_lock:
                    if self.server.match_service.is_busy("experiment"):
                        raise MatchError("Wait for the experiment to finish before changing installed AIs.")
                    if self.server.match_service.is_busy("match"):
                        raise MatchError("Wait for the test queue to finish before changing installed AIs.")
                    if self.server.match_service.is_busy("scan"):
                        raise MatchError("Wait for the installed-content scan to finish before changing installed AIs.")
                    found = discovery.discover(bar_root)
                    if engine not in found.engines:
                        raise ValueError("Selected engine is not installed.")
                    if pinned:
                        pinned_versions = installation.pin_version(found.data, engine, short_name, version)
                    else:
                        pinned_versions = installation.unpin_version(found.data, engine, short_name, version)
                return self._json(200, {
                    "project": short_name,
                    "engine": engine,
                    "version": version,
                    "pinned": pinned,
                    "pinned_versions": list(pinned_versions),
                })
            if parsed.path in {"/api/install", "/api/remove"}:
                with self.server.write_lock:
                    if self.server.match_service.is_busy("experiment"):
                        raise MatchError("Wait for the experiment to finish before changing installed AIs.")
                    if self.server.match_service.is_busy("match"):
                        raise MatchError("Wait for the test queue to finish before changing installed AIs.")
                    if self.server.match_service.is_busy("scan"):
                        raise MatchError("Wait for the installed-content scan to finish before changing installed AIs.")
                    change = self._install if parsed.path == "/api/install" else self._remove
                    return self._json(200, change(payload))
            if parsed.path == "/api/match/cache":
                self._require_fields(payload, ("bar_root", "engine"))
                return self._json(200, {"content": self.server.match_service.cached_content(
                    self._string(payload["bar_root"], "bar_root"),
                    self._string(payload["engine"], "engine"),
                )})
            if parsed.path == "/api/match/scan":
                self._require_fields(payload, ("bar_root", "engine"))
                with self.server.write_lock:
                    return self._json(200, self.server.match_service.scan(
                        self._string(payload["bar_root"], "bar_root"),
                        self._string(payload["engine"], "engine"),
                    ))
            if parsed.path == "/api/catalog/start":
                self._require_fields(payload, ("bar_root", "engine", "game"))
                return self._json(200, self.server.match_service.catalog(
                    self._string(payload["bar_root"], "bar_root"),
                    self._string(payload["engine"], "engine"),
                    self._string(payload["game"], "game"),
                ))
            if parsed.path == "/api/catalog/cancel":
                self._require_fields(payload, ("id",))
                return self._json(200, self.server.match_service.cancel(self._string(payload["id"], "id")))
            if parsed.path == "/api/match/start":
                self._require_fields(payload, (
                    "bar_root", "engine", "game", "map_name", "players", "minutes", "skip_smoke",
                ))
                record_demo = payload.get("record_demo", False)
                if type(record_demo) is not bool:
                    raise ValueError("record_demo must be a boolean.")
                record_telemetry = payload.get("record_telemetry", False)
                if type(record_telemetry) is not bool:
                    raise ValueError("record_telemetry must be a boolean.")
                extra_units = payload.get("extra_units", False)
                if type(extra_units) is not bool:
                    raise ValueError("extra_units must be a boolean.")
                with self.server.write_lock:
                    return self._json(200, self.server.match_service.start(
                        payload["bar_root"],
                        payload["engine"],
                        payload["game"],
                        payload["map_name"],
                        payload["players"],
                        payload["minutes"],
                        payload["skip_smoke"],
                        series=payload.get("series"), record_demo=record_demo,
                        record_telemetry=record_telemetry, extra_units=extra_units,
                        parallel_games=payload.get("parallel_games"), start_options=payload.get("start_options"),
                    ))
            if parsed.path == "/api/match/cancel-game":
                self._require_fields(payload, ("id", "game_index"))
                index = payload["game_index"]
                if type(index) is not int or index < 1:
                    raise ValueError("game_index must be a positive integer.")
                return self._json(200, self.server.match_service.cancel_game(
                    self._string(payload["id"], "id"), index,
                ))
            if parsed.path == "/api/match/parallel":
                self._require_fields(payload, ("parallel_games",))
                return self._json(200, self.server.match_service.set_parallel_games(payload["parallel_games"]))
            if parsed.path == "/api/match/replay/copy":
                self._require_fields(payload, ("run_id", "path"))
                selected = load_settings(self.server.settings_path)
                if selected is None:
                    raise ValueError("Choose and save a BAR installation before copying a replay.")
                return self._json(200, self.server.match_service.copy_replay(
                    self._string(payload["run_id"], "run_id"), self._string(payload["path"], "path"),
                    selected.bar_root, selected.engine,
                ))
            if parsed.path == "/api/experiment/literal":
                from . import studio_sweeps
                self._require_fields(payload, ("project", "profile", "path", "line", "column", "sha256"))
                project = self._project(self._string(payload["project"], "project"))
                profile = projects._profile_path(project, self._string(payload["profile"], "profile"))
                return self._json(200, studio_sweeps.preview_literal(
                    profile, payload["path"], payload["line"], payload["column"], payload["sha256"],
                ))
            if parsed.path == "/api/experiment/start":
                fields = ("bar_root", "engine", "game", "maps", "minutes", "game_limit", "seconds_limit", "mode", "players")
                self._require_fields(payload, tuple(field for field in fields if field not in ("game_limit", "seconds_limit")))
                with self.server.write_lock:
                    return self._json(200, self.server.match_service.start_experiment(
                        *(payload.get(field) for field in fields), sweep=payload.get("sweep"),
                        parallel_games=payload.get("parallel_games"), start_options=payload.get("start_options"),
                        record_demo=payload.get("record_demo", False),
                        **{key: payload[key] for key in ("seed", "limit_mode", "win_rate_step", "games_per_faction_pair")
                           if key in payload},
                    ))
            if parsed.path == "/api/experiment/pause":
                self._require_fields(payload, ("id", "paused"))
                return self._json(200, self.server.match_service.pause_experiment(
                    payload["paused"], self._string(payload["id"], "id"),
                ))
            if parsed.path == "/api/experiment/promote":
                self._require_fields(payload, ("id", "candidate_id", "name"))
                with self.server.write_lock:
                    return self._json(200, self.server.match_service.promote_experiment(
                        self._string(payload["id"], "id"), self._string(payload["candidate_id"], "candidate_id"),
                        self._string(payload["name"], "name"),
                    ))
            if parsed.path == "/api/match/history/delete":
                if set(payload) == {"all"} and payload["all"] is True:
                    return self._json(200, self.server.match_service.delete_history())
                if set(payload) == {"id"}:
                    return self._json(200, self.server.match_service.delete_history(
                        self._string(payload["id"], "id"),
                    ))
                raise ValueError("Choose one match history ID or request deletion of all match history.")
            if parsed.path == "/api/experiment/delete":
                if set(payload) == {"all"} and payload["all"] is True:
                    return self._json(200, self.server.match_service.delete_experiments())
                if set(payload) == {"id"}:
                    return self._json(200, self.server.match_service.delete_experiments(
                        self._string(payload["id"], "id"),
                    ))
                raise ValueError("Choose one saved experiment ID or request deletion of all experiment results.")
            if parsed.path == "/api/analysis/summarize":
                allowed = {
                    "source", "experiment_id", "run_ids", "replay_files", "project", "profile",
                    "map_name", "query", "mode", "faction", "focus", "min_seconds", "max_seconds",
                    "checkpoints", "limit",
                }
                if not set(payload) <= allowed:
                    raise ValueError("Unsupported summarize parameter.")
                return self._json(200, replay_analysis.summarize_replays(
                    self.server.match_service.root, self._bar_root(), **payload,
                ))
            if parsed.path == "/api/analysis/compare":
                self._require_fields(payload, ("cohort_a", "cohort_b"))
                if not set(payload) <= {"cohort_a", "cohort_b", "checkpoints"}:
                    raise ValueError("Unsupported compare parameter.")
                return self._json(200, replay_analysis.compare_cohorts(
                    self.server.match_service.root, self._bar_root(), **payload,
                ))
            if parsed.path == "/api/analysis/search-logs":
                allowed = {
                    "run_ids", "experiment_id", "project", "profile", "map_name",
                    "pattern", "preset", "ignore_case", "context_lines",
                    "max_runs", "max_matches_per_run", "dedupe",
                }
                if not set(payload) <= allowed:
                    raise ValueError("Unsupported search-logs parameter.")
                return self._json(200, replay_analysis.search_match_logs(
                    self.server.match_service.root, **payload,
                ))
            if parsed.path == "/api/map-bench/survey":
                self._require_fields(payload, ("project", "map_name"))
                project_dir = self._project(self._string(payload["project"], "project"))
                profile_key = str(payload.get("profile") or "").strip()
                map_name = self._string(payload["map_name"], "map_name")
                configured = load_settings(self.server.settings_path)
                if configured is None:
                    raise map_bench.MapBenchError("Configure your BAR installation in Test match first.")
                cached = self.server.match_service.cached_content(configured.bar_root, configured.engine)
                return self._json(200, map_bench.generate_t0_survey(
                    self.server.settings_path.parent,
                    self.server.match_service.local_data,
                    project_dir,
                    profile_key,
                    configured.bar_root,
                    configured.engine,
                    map_name,
                    cached,
                ))
            if parsed.path == "/api/map-bench/annotations":
                self._require_fields(payload, ("project", "map_name", "annotations"))
                project_dir = self._project(self._string(payload["project"], "project"))
                map_name = self._string(payload["map_name"], "map_name")
                with self.server.write_lock:
                    return self._json(200, map_bench.save_annotations(
                        project_dir, map_name, payload["annotations"],
                    ))
            if parsed.path == "/api/match/cancel":
                expected = self._string(payload["id"], "id") if "id" in payload else None
                return self._json(200, self.server.match_service.cancel(expected))
            with self.server.write_lock:
                return self._json(200, self._save_settings(payload))
        except Exception as error:
            return self._handle_error(error)

    def do_HEAD(self) -> None:
        self._error(405, "Method not allowed.")

    def do_OPTIONS(self) -> None:
        self._error(405, "Method not allowed.")

    def log_message(self, _format: str, *args: Any) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self._send_headers(status, len(body), content_type)
        self.wfile.write(body)

    def _send_headers(self, status: int, length: int, content_type: str, *, filename: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _handle_error(self, error: Exception) -> None:
        if isinstance(error, (projects.ProjectError, project_history.HistoryError, game_sources.GameSourceError, installation.InstallationError,
                              discovery.DiscoveryError, map_bench.MapBenchError, SettingsError, MatchError,
                              OSError, ValueError)):
            self._error(400, str(error)[:1000])
        elif isinstance(error, (KeyError, TypeError)):
            self._error(400, "Invalid request.")
        else:
            traceback.print_exception(type(error), error, error.__traceback__)
            self._error(500, "The request could not be completed.")

    def _valid_host_origin(self) -> bool:
        expected_host = f"127.0.0.1:{self.server.server_port}"
        host = self.headers.get("Host", "")
        if host.casefold() != expected_host.casefold():
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
            return (
                parsed.scheme == "http"
                and parsed.netloc.casefold() == expected_host.casefold()
                and parsed.path in ("", "/")
                and not parsed.query
                and not parsed.fragment
                and parsed.username is None
                and parsed.password is None
            )
        except ValueError:
            return False

    def _authorized(self) -> bool:
        supplied = self.headers.get("X-Workshop-Token", "")
        return bool(supplied) and hmac.compare_digest(supplied, self.server.session_token)

    def _touch_client(self) -> None:
        client_id = self.headers.get("X-Workshop-Client", "")
        if client_id and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", client_id):
            self.server.register_client(client_id)

    def _read_json(self, *, allow_empty: bool = False, limit: int = MAX_REQUEST_BYTES) -> dict[str, Any]:
        length = self._body_length(limit, allow_empty=allow_empty)
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("Incomplete request body.")
        if allow_empty and length == 0:
            return {}
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError("Request body must be valid UTF-8 JSON.") from error
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def _body_length(self, limit: int, *, allow_empty: bool = False) -> int:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ValueError("Transfer-encoded requests are not supported.")
        lengths = self.headers.get_all("Content-Length", [])
        if allow_empty and not lengths:
            return 0
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self.close_connection = True
            raise ValueError("A valid Content-Length header is required.")
        length = int(lengths[0])
        if length > limit:
            self.close_connection = True
            raise ValueError("Request body is too large.")
        return length

    @staticmethod
    def _require_fields(payload: dict[str, Any], fields: tuple[str, ...]) -> None:
        if any(field not in payload for field in fields):
            raise ValueError("Missing required request fields.")

    @staticmethod
    def _string(value: object, label: str) -> str:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError(f"{label} must be a non-empty string.")
        return value

    @staticmethod
    def _initialize_history(project: Path) -> str | None:
        try:
            project_history.ensure(project)
        except (project_history.HistoryError, OSError) as error:
            return str(error)
        return None

    def _state_projects(self, issues: list[dict[str, str]] | None = None, *,
                        initialize_history: bool = True) -> list[dict[str, Any]]:
        result = []
        if issues is None:
            issues = []
        root = self.server.projects_root
        with self.server.write_lock:
            for key, name in projects.list_projects(root, issues=issues):
                project = root / key
                try:
                    metadata = projects.project_metadata(project)
                    default = metadata["default_profile"]
                    profiles = projects.list_profiles(project, issues=issues)
                    if default not in dict(profiles):
                        issues.append({"project": key, "profile": default, "message": "Default profile is unavailable."})
                except (projects.ProjectError, OSError) as error:
                    issues.append({"project": key, "message": str(error)})
                    continue
                entry = {
                    "key": key,
                    "name": name,
                    "default_profile": default,
                    "design_ui": metadata.get("design_ui", ""),
                    "profiles": [{"key": profile_key, "name": profile_name}
                                 for profile_key, profile_name in profiles],
                }
                if initialize_history:
                    entry["history_error"] = self._initialize_history(project)
                try:
                    legacy = legacy_native.inspect_project(project)
                except (projects.ProjectError, OSError):
                    legacy = None
                if legacy is not None:
                    entry["legacy_native"] = legacy
                result.append(entry)
        return result

    def _settings(self) -> dict[str, str] | None:
        configured = load_settings(self.server.settings_path)
        return None if configured is None else {
            "bar_root": configured.bar_root,
            "engine": configured.engine,
        }

    def _bar_root(self) -> Path | None:
        configured = load_settings(self.server.settings_path)
        root = Path(configured.bar_root).expanduser() if configured else discovery.default_root()
        if not configured and root is not None and not (root / "data").is_dir():
            root = None
        return root

    def _preferences_path(self) -> Path:
        return self.server.settings_path.with_name("studio-preferences.json")

    def _clone_project(self, payload: dict[str, Any]) -> dict[str, str]:
        self._require_fields(payload, ("project", "name"))
        source = self._project(self._string(payload["project"], "project"))
        name = self._string(payload["name"], "name").strip()
        key = projects._key(name, project=True)
        projects.validate_deploy_name(key)
        root = self.server.projects_root
        if _is_link(root):
            raise ValueError("Projects directory cannot be a link.")
        root.mkdir(parents=True, exist_ok=True)
        if any(child.name.casefold() == key.casefold() for child in root.iterdir()):
            raise projects.ProjectError(f"{key!r} already exists in {root}.")
        self._check_project_tree(source)
        try:
            with tempfile.TemporaryDirectory(prefix=".staging-", dir=root) as temporary:
                staged = Path(temporary) / key
                shutil.copytree(source, staged, symlinks=True,
                                ignore=lambda directory, names: {name for name in names if
                                    Path(directory) == source and name.casefold() == ".git"})
                self._check_project_tree(staged)
                metadata_path = staged / "project.json"
                try:
                    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as error:
                    raise projects.ProjectError(f"Cannot read project metadata: {error}") from error
                if not isinstance(metadata, dict) or any(
                    not isinstance(metadata.get(field), str) or not metadata[field]
                    for field in ("name", "short_name", "default_profile")
                ):
                    raise projects.ProjectError(f"Invalid metadata: {metadata_path}")
                metadata["name"] = name
                metadata["short_name"] = key
                metadata_path.write_text(
                    json.dumps(metadata, indent=2) + "\n",
                    encoding="utf-8",
                    newline="",
                )
                projects.list_profiles(staged)
                if any(child.name.casefold() == key.casefold() for child in root.iterdir()):
                    raise projects.ProjectError(f"{key!r} already exists in {root}.")
                projects.rename_directory(staged, root / key)
        except OSError as error:
            raise projects.ProjectError(f"Cannot clone project: {error}") from error
        result = {"project": key, "name": name}
        error = self._initialize_history(root / key)
        if error:
            result["history_error"] = error
        return result

    def _sources(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._require_fields(payload, ("bar_root",))
        bar_root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
        found = discovery.discover(bar_root)
        sources, suggested = game_sources.list_game_sources(found.data, found.game_directory)
        return {
            "sources": [
                {"label": source.label, "game_name": source.game_name}
                for source in sources
            ],
            "suggested": suggested.label if suggested is not None else None,
        }

    def _stock_source(self, payload: dict[str, Any]) -> game_sources.GameSource:
        bar_root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
        source_label = self._string(payload["source"], "source")
        found = discovery.discover(bar_root)
        sources = game_sources.list_game_sources(found.data, found.game_directory)[0]
        matches = [source for source in sources if source.label == source_label]
        if len(matches) != 1:
            raise game_sources.GameSourceError("Selected game source is no longer available.")
        return matches[0]

    def _default_build_engine(self) -> str:
        configured = load_settings(self.server.settings_path)
        if configured is not None and configured.engine in native_build.SUPPORTED_ENGINES:
            return configured.engine
        return native_build.ENGINE

    def _create_project(self, payload: dict[str, Any]) -> dict[str, str]:
        template = self._string(payload["template"], "template") if "template" in payload else "bar"
        if template in ("scratch", "rust"):
            if set(payload) - {"template", "name"}:
                raise ValueError("Invalid fields for the from-scratch AI template.")
            self._require_fields(payload, ("name",))
            name = self._string(payload["name"], "name")
            target_engine = self._default_build_engine()
            created = (
                projects.create_rust_project(self.server.projects_root, name, engine=target_engine)
                if template == "rust"
                else projects.create_scratch_project(self.server.projects_root, name, engine=target_engine)
            )
            default_profile = "default"
        elif template == "bar":
            if set(payload) - {"bar_root", "source", "name", "template"}:
                raise ValueError("Invalid fields for creating an AI from BAR.")
            self._require_fields(payload, ("bar_root", "source", "name"))
            name = self._string(payload["name"], "name")
            source = self._stock_source(payload)
            with game_sources.stock_directory(source, self.server.projects_root) as stock:
                created = projects.create_project(
                    self.server.projects_root,
                    name,
                    stock,
                    source_label=source.label,
                )
            default_profile = "hard"
        else:
            raise ValueError("Choose a valid AI template.")
        result = {"project": created.name, "profile": default_profile, "name": name.strip()}
        error = self._initialize_history(created)
        if error:
            result["history_error"] = error
        return result

    def _manage_project(self, payload: dict[str, Any]) -> dict[str, str]:
        self._require_fields(payload, ("project", "action"))
        project = self._project(self._string(payload["project"], "project"))
        action = self._string(payload["action"], "action")
        profile = ""
        if action in ("delete_project", "delete_profile") and payload.get("confirm") is not True:
            raise ValueError("Confirm the deletion before proceeding.")
        if action == "delete_project":
            self._check_project_tree(project)
            projects.delete_project(self.server.projects_root, project.name)
            self.server.runtime_builds.cancel_for(project.name)
            return {"project": "", "profile": ""}
        if action == "rename_project":
            projects.rename_project(project, self._string(payload.get("name"), "name"))
            return {"project": project.name}
        if action == "set_design_ui":
            raw_design_ui = payload.get("design_ui", "")
            if raw_design_ui is None:
                raw_design_ui = ""
            if not isinstance(raw_design_ui, str) or "\x00" in raw_design_ui:
                raise ValueError("design_ui must be a string.")
            design_ui = projects.set_design_ui(project, raw_design_ui)
            return {"project": project.name, "design_ui": design_ui}
        elif action == "create_profile":
            self._require_fields(payload, ("bar_root", "source", "name"))
            source = self._stock_source(payload)
            with game_sources.stock_directory(source, self.server.projects_root) as stock:
                profile = projects.create_profile_from_hard(
                    project, self._string(payload["name"], "name"), stock, source_label=source.label,
                ).name
        elif action in ("rename_profile", "set_default", "delete_profile"):
            profile = self._string(payload.get("profile"), "profile")
            if action == "rename_profile":
                projects.rename_profile(project, profile, self._string(payload.get("name"), "name"))
            elif action == "set_default":
                projects.set_default_profile(project, profile)
            else:
                projects.delete_profile(project, profile)
                profile = ""
        else:
            raise ValueError("Unknown project management action.")
        return {"project": project.name, "profile": profile}

    def _migrate_native(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {"project", "action", "profile", "replace", "confirm", "name", "remove_from_source"}
        if not set(payload) <= allowed:
            raise ValueError("Unknown legacy migration fields.")
        self._require_fields(payload, ("project", "action"))
        project = self._project(self._string(payload["project"], "project"))
        action = self._string(payload["action"], "action")
        job = self.server.runtime_builds.job
        if job and job["state"] == "running" and job["project"] == project.name:
            raise ValueError("Wait for or cancel the running native build before updating this project.")
        profile = self._string(payload["profile"], "profile") if "profile" in payload else ""
        name = self._string(payload["name"], "name") if "name" in payload else ""
        for field in ("replace", "confirm", "remove_from_source"):
            if field in payload and not isinstance(payload[field], bool):
                raise ValueError(f"{field} must be a boolean.")
        return legacy_native.migrate_project(
            self.server.projects_root,
            project,
            action,
            profile=profile,
            replace=payload.get("replace", False),
            confirm=payload.get("confirm", False),
            name=name,
            remove_from_source=payload.get("remove_from_source", False),
        )

    @staticmethod
    def _page_values(query: dict[str, list[str]]) -> tuple[int, int]:
        if (not set(query) <= {"offset", "limit"}
                or any(len(values) != 1 or not re.fullmatch(r"[0-9]{1,10}", values[0]) for values in query.values())):
            raise ValueError("Provide a nonnegative offset and a positive page limit.")
        return int(query.get("offset", ["0"])[0]), int(query.get("limit", ["25"])[0])

    @staticmethod
    def _query_fields(query: str, *fields: str) -> dict[str, str]:
        values = urllib.parse.parse_qs(query, strict_parsing=True)
        if set(values) != set(fields) or any(len(value) != 1 for value in values.values()):
            raise ValueError(f"Supply one value for each parameter: {', '.join(fields)}.")
        return {field: values[field][0] for field in fields}

    def _read_archive(self, archive) -> None:
        remaining = self._body_length(project_archive.MAX_ARCHIVE_BYTES)
        while remaining:
            chunk = self.rfile.read(min(remaining, 64 * 1024))
            if not chunk:
                raise ValueError("Incomplete ZIP upload.")
            archive.write(chunk)
            remaining -= len(chunk)
        archive.seek(0)

    def _import_project(self) -> dict[str, str]:
        with tempfile.TemporaryFile() as archive:
            self._read_archive(archive)
            with self.server.write_lock:
                project = project_archive.load(self.server.projects_root, archive)
                return {"project": project.name, "profile": projects.project_metadata(project)["default_profile"]}

    def _import_profile(self, query: str) -> dict[str, str]:
        fields = self._query_fields(query, "project", "name")
        with tempfile.TemporaryFile() as archive:
            self._read_archive(archive)
            with self.server.write_lock:
                project = self._project(fields["project"])
                profile = profile_exchange.load_archive(project, fields["name"], archive)
        return {"project": project.name, "profile": profile.name}

    def _runtime_target(self, project_key: str) -> Path:
        return self._project(self._string(project_key, "project"))

    @staticmethod
    def _runtime_query(query: str, *extra: str) -> dict[str, str]:
        values = urllib.parse.parse_qs(query, strict_parsing=True)
        required = {"project", *extra}
        if set(values) != required or any(len(items) != 1 for items in values.values()):
            raise ValueError("Supply a project.")
        return {key: items[0] for key, items in values.items()}

    def _send_build_log_download(self, job_id: str) -> None:
        with self.server.write_lock:
            path = self._build_log_path(job_id)
            with path.open("rb") as stream:
                data = stream.read(native_build.MAX_LOG_BYTES)
        self._send_headers(200, len(data), "text/plain; charset=utf-8", filename="build.log")
        self.wfile.write(data)

    def _runtime_get(self, endpoint: str, query: str) -> None:
        builds = self.server.runtime_builds
        if endpoint in {"/api/runtime/job", "/api/runtime/log"}:
            params = urllib.parse.parse_qs(query)
            if endpoint == "/api/runtime/job" and "output" in params:
                fields = self._query_fields(query, "id", "output")
                if fields["output"] == "download":
                    return self._send_build_log_download(fields["id"])
                if fields["output"] == "tail":
                    with self.server.write_lock:
                        result = self._build_log(fields["id"])
                    return self._json(200, {"tail": result["text"]})
                raise ValueError("Use output=tail or output=download.")
            if endpoint == "/api/runtime/log" and "download" in params:
                fields = self._query_fields(query, "id", "download")
                if fields["download"] != "1":
                    raise ValueError("Use download=1 to download the full build log.")
                return self._send_build_log_download(fields["id"])
            job_id = self._query_fields(query, "id")["id"]
            with self.server.write_lock:
                if endpoint == "/api/runtime/job":
                    return self._json(200, {"build": builds.job_status(job_id)})
                result = self._build_log(job_id)
            return self._json(200, {"tail": result["text"]})
        fields = self._runtime_query(query, *(("kind",) if endpoint == "/api/runtime/file" else ()))
        with self.server.write_lock:
            project = self._runtime_target(fields["project"])
            if endpoint == "/api/runtime":
                return self._json(200, builds.status(project))
            if fields["kind"] not in {"dll", "source"}:
                raise ValueError("Choose DLL or source.")
            runtime = native_runtime.attached(project)
            path = getattr(runtime, fields["kind"], None)
            if path is None:
                return self._error(404, "The runtime does not include that file.")
            stream = path.open("rb")
        with stream:
            self._send_headers(200, os.fstat(stream.fileno()).st_size, "application/octet-stream", filename=path.name)
            shutil.copyfileobj(stream, self.wfile)

    def _build_log_path(self, job_id: str) -> Path:
        builds = self.server.runtime_builds
        path = builds.log_path(job_id)
        if self._path_has_link(builds.directory, path):
            raise ValueError("The build log path cannot be a link.")
        return path

    def _build_log(self, job_id: str, offset: int | None = None) -> dict:
        path = self._build_log_path(job_id)
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            start = max(0, size - 64 * 1024) if offset is None else min(offset, size)
            stream.seek(start)
            data = stream.read(min(size - start, 64 * 1024))
        return {"text": data.decode("utf-8", errors="replace"), "total_bytes": size,
                "next_offset": start + len(data) if start + len(data) < size else None}

    def _cpp_target(self, fields: dict, *, selected: bool) -> Path:
        if selected:
            workspace = load_studio_preferences(self._preferences_path()).get("workspace", {})
            if not workspace.get("project"):
                raise ValueError("Open an AI project in Studio first.")
            if fields and fields.get("project") != workspace["project"]:
                raise ValueError("Studio's open AI project changed. Check the selected project before continuing.")
            fields = workspace
        return self._project(self._string(fields["project"], "project"))

    @staticmethod
    def _native_workspace(project: Path):
        has_cpp = cpp_workspace.enabled(project)
        has_rust = rust_workspace.enabled(project)
        if has_cpp and has_rust:
            raise projects.ProjectError("An AI project cannot contain both cpp and rust source folders.")
        if has_rust:
            return "rust", rust_workspace
        return "cpp", cpp_workspace

    def _cpp_status(self, project: Path) -> dict:
        has_cpp = cpp_workspace.enabled(project)
        has_rust = rust_workspace.enabled(project)
        enabled = has_cpp or has_rust
        language = "rust" if has_rust and not has_cpp else "cpp"
        workspace = rust_workspace if language == "rust" else cpp_workspace
        builds = self.server.runtime_builds
        job = builds.cpp_job(project.name)
        running = builds.job
        result = {"project": project.name, "enabled": enabled, "valid": False,
                  "language": language, "directory": workspace.DIRECTORY,
                  "dll_stale": False,
                  "build": builds.describe_job(job) if job else None,
                  "busy": bool(running and running["state"] == "running" and running is not job)}
        if has_cpp and has_rust:
            result["error"] = "An AI project cannot contain both cpp and rust source folders."
            return result
        if enabled:
            try:
                files = workspace.source_files(project / workspace.DIRECTORY)
            except (ValueError, OSError, projects.ProjectError) as error:
                result["error"] = str(error)
            else:
                result.update(valid=True, source_files=len(files))
                try:
                    runtime = native_runtime.attached(project)
                except (OSError, projects.ProjectError):
                    runtime = None
                matches_kind = (runtime.from_rust if language == "rust" else runtime.from_cpp) if runtime else False
                if runtime is not None and matches_kind and runtime.dll is not None and runtime.source is not None:
                    result["dll_stale"] = not workspace.matches_source_archive(project, runtime.source, files=files)
        return result

    def _cpp_get(self, query: str, *, selected: bool) -> dict:
        values = urllib.parse.parse_qs(query, strict_parsing=True) if query else {}
        if any(len(value) != 1 for value in values.values()):
            raise ValueError("Supply each C++ query field once.")
        fields = {key: value[0] for key, value in values.items()}
        action = fields.get("action", "status")
        target = {"project"}
        allowed = {"status": target, "prerequisites": target | {"action"}}
        if selected:
            allowed.update(list=target | {"action"}, read=target | {"action", "path"},
                           log=target | {"action", "id", "offset"})
        if action not in allowed or (fields.keys() != allowed[action] and not (selected and not fields)):
            raise ValueError("Supply a valid C++ query for the selected AI project.")
        with self.server.write_lock:
            project = self._cpp_target(fields, selected=selected)
            if action == "status":
                return self._cpp_status(project)
            if action == "log":
                job = self.server.runtime_builds.get_job(fields["id"])
                offset = int(fields["offset"])
                if offset < 0 or not job.get("cpp") or job["project"] != project.name:
                    raise ValueError("Supply a C++ build ID for the open AI project and a nonnegative offset.")
                return self._build_log(fields["id"], offset)
            language, workspace = self._native_workspace(project)
            if action == "list":
                return {"files": list(workspace.source_files(project / workspace.DIRECTORY))}
            if action == "read":
                return workspace.read_file(project, fields["path"])
        prereqs = rust_build.prerequisites() if language == "rust" else native_build.prerequisites()
        return {"project": project.name, "prerequisites": prereqs}

    def _cpp_post(self, payload: dict, *, selected: bool) -> dict:
        fields = {"project", "action"}
        self._require_fields(payload, ("project", "action"))
        project = self._cpp_target(payload, selected=selected)
        action = payload["action"]
        if action == "enable" and payload.keys() == fields:
            cpp_workspace.enable(project)
        elif action == "build" and fields <= payload.keys() <= fields | {"restart", "fast", "engine"}:
            restart = self._string(payload["restart"], "restart") if "restart" in payload else ""
            fast = payload.get("fast", False)
            if type(fast) is not bool:
                raise ValueError("fast must be a boolean.")
            target_engine = self._string(payload["engine"], "engine") if "engine" in payload else self._default_build_engine()
            self.server.runtime_builds.start_cpp(project, self.server.begin_request, self.server.end_request,
                                                 restart=restart, fast=fast, engine=target_engine)
        elif selected and action == "save" and payload.keys() == fields | {"path", "sha256", "text"}:
            relative = self._string(payload["path"], "path")
            revision = self._string(payload["sha256"], "sha256")
            if not re_full_sha256(revision) or not isinstance(payload["text"], str):
                raise ValueError("Supply the source's SHA-256 revision and its full replacement text.")
            _, workspace = self._native_workspace(project)
            return workspace.save_file(project, relative, revision.lower(), payload["text"])
        else:
            raise ValueError("Choose a valid C++ action.")
        return self._cpp_status(project)

    def _runtime_attach(self, query: str) -> dict:
        fields = self._runtime_query(query)
        header_limit = native_runtime.MAX_MANIFEST_BYTES
        remaining = self._body_length(header_limit + native_runtime.MAX_DLL_BYTES + native_runtime.MAX_SOURCE_BYTES)
        raw = self.rfile.readline(min(header_limit + 1, remaining))
        if len(raw) > header_limit or not raw.endswith(b"\n"):
            raise ValueError("Invalid native runtime upload header.")
        remaining -= len(raw)
        try:
            metadata = json.loads(raw.decode("utf-8"))
        except (RecursionError, ValueError) as error:
            raise ValueError("Invalid native runtime upload metadata.") from error
        required = {"engine", "dll_bytes", "source_bytes"}
        if not isinstance(metadata, dict) or not required <= metadata.keys() <= (
            required | {"recipe", "source_url", "source_revision"}
        ):
            raise ValueError("Invalid native runtime upload metadata.")
        sizes = (metadata.pop("dll_bytes"), metadata.pop("source_bytes"))
        if (any(type(size) is not int or not 0 <= size <= limit for size, limit in zip(
            sizes, (native_runtime.MAX_DLL_BYTES, native_runtime.MAX_SOURCE_BYTES),
        )) or sum(sizes) != remaining or not remaining or any(not isinstance(value, str) for value in metadata.values())):
            raise ValueError("Invalid native runtime upload size or metadata.")
        with tempfile.TemporaryDirectory(prefix="studio-runtime-") as temporary:
            staging = Path(temporary)
            paths = []
            for filename, remaining in zip(("SkirmishAI.dll", "source.zip"), sizes):
                path = staging / filename if remaining else None
                paths.append(path)
                if path is None:
                    continue
                with path.open("xb") as output:
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 64 * 1024))
                        if not chunk:
                            raise ValueError("Incomplete native runtime upload.")
                        output.write(chunk)
                        remaining -= len(chunk)
            bundle = native_runtime.create_bundle(staging / "runtime", **metadata, dll=paths[0], source=paths[1])
            with self.server.write_lock:
                project = self._runtime_target(fields["project"])
                native_runtime.set_runtime(project, bundle.path)
                return self.server.runtime_builds.status(project)

    def _runtime_action(self, payload: dict[str, Any]) -> dict:
        self._require_fields(payload, ("project", "action"))
        if set(payload) - {"project", "action"}:
            raise ValueError("Invalid native runtime action.")
        project = self._runtime_target(payload["project"])
        builds = self.server.runtime_builds
        action = payload["action"]
        if action == "build":
            builds.start(project, self.server.begin_request, self.server.end_request)
        elif action == "remove":
            native_runtime.set_runtime(project, None)
        else:
            raise ValueError("Choose a valid native runtime action.")
        return builds.status(project)

    def _merge_profile(self, payload: dict[str, Any], *, save: bool) -> dict[str, Any]:
        required = ("project", "profile", "other_project", "other_profile", "prefer")
        if save:
            required += ("name", "revision")
        self._require_fields(payload, required)
        fields = {field: self._string(payload[field], field) for field in required}
        if fields["prefer"] not in {"selected", "other"}:
            raise ValueError("Choose which profile to prefer on conflict.")
        if save and not re_full_sha256(fields["revision"]):
            raise ValueError("A valid merge preview revision is required.")
        stale = "A source profile changed. Preview the merge again before creating the profile."
        try:
            project = self._project(fields["project"])
            selected = projects._profile_path(project, fields["profile"])
            other_project = self._project(fields["other_project"])
            other = projects._profile_path(other_project, fields["other_profile"])
            if selected == other:
                raise ValueError("Choose two different profiles to merge.")
            sources = (selected, other) if fields["prefer"] == "selected" else (other, selected)
            preferred_files, other_files = (profile_exchange.read(source)[1] for source in sources)
            target_runtime = native_runtime.attached(project)
            other_runtime = native_runtime.attached(other_project)
        except (projects.ProjectError, ValueError, OSError) as error:
            if save:
                raise profile_exchange.StalePreview(stale) from error
            raise
        revision = profile_exchange.source_revision(preferred_files, other_files)
        runtime_ids = tuple(item.fingerprint if item is not None else "stock"
                            for item in (target_runtime, other_runtime))
        if runtime_ids != ("stock", "stock"):
            revision = hashlib.sha256("\n".join((revision, *runtime_ids)).encode("ascii")).hexdigest()
        if save and fields["revision"] != revision:
            raise profile_exchange.StalePreview(stale)
        files, report = profile_exchange.merge(preferred_files, other_files)
        if not save:
            return {"files": report, "revision": revision,
                    "runtime": {"selected": target_runtime.summary() if target_runtime else None,
                                "differs": runtime_ids[0] != runtime_ids[1],
                                "ai": True},
                    "candidate": [{"path": path, "text": data.decode("utf-8")} for path, data in files.items()]}
        created = profile_exchange.save_merge(project, fields["name"], files)
        return {"project": project.name, "profile": created.name}

    @staticmethod
    def _check_project_tree(root: Path) -> None:
        if _is_link(root) or not root.is_dir():
            raise projects.ProjectError(f"Project is not a regular directory: {root}")
        try:
            project_history._check_tree(root)
        except project_history.HistoryError as error:
            raise projects.ProjectError(str(error)) from error

    def _project(self, key: str) -> Path:
        if _is_link(self.server.projects_root):
            raise ValueError("Projects directory cannot be a link.")
        return projects.project_path(self.server.projects_root.resolve(), key)

    def _telemetry_project_slugs_for_key(self, project_key: str) -> set[str] | None:
        cleaned = project_key.strip()
        if not cleaned:
            return None
        project_dir = self._project(cleaned)
        metadata = projects._project_entry(project_dir)
        slugs = {
            slug
            for value in (cleaned, metadata.get("short_name", ""), metadata.get("name", ""))
            if (slug := normalize_ai_slug(value))
        }
        return slugs or None

    def _telemetry_project_slugs(self, query: str) -> set[str] | None:
        if not query:
            return None
        parsed = urllib.parse.parse_qs(query, keep_blank_values=True, strict_parsing=True)
        if set(parsed) - {"project"} or any(len(v) != 1 for v in parsed.values()):
            raise ValueError("Supply optional project key only.")
        project_key = parsed.get("project", [""])[0].strip()
        return self._telemetry_project_slugs_for_key(project_key)

    def _profile(self, payload: dict[str, Any], *, file_path: str | None = None,
                 metadata_only: bool = False) -> list[dict[str, str]]:
        self._require_fields(payload, ("project", "profile"))
        project_dir = self._project(self._string(payload["project"], "project"))
        profile_key = self._string(payload["profile"], "profile")
        profile = projects._profile_path(project_dir, profile_key)
        result = []
        files = projects.profile_files(profile)
        total = (profile / "profile.json").stat().st_size
        count = len(files) + 1
        projects.check_workspace_size(total, total, count)
        if file_path is not None:
            files = [relative for relative in files if relative.as_posix() == file_path]
            if not files:
                raise ValueError("The path is not an editable file in the selected project profile.")
        for relative in files:
            path = profile / relative
            if self._path_has_link(profile, path):
                raise ValueError("Profile files cannot be links.")
            size = path.stat().st_size
            projects.check_workspace_size(size, total + size, count)
            raw = profile_text.read(path)
            total += len(raw)
            projects.check_workspace_size(len(raw), total, count)
            entry = {
                "path": relative.as_posix(),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            if not metadata_only:
                entry["text"] = raw.decode("utf-8")
            result.append(entry)
        return result

    def _save(self, payload: dict[str, Any]) -> list[dict[str, str]]:
        self._require_fields(payload, ("project", "profile", "files"))
        project_dir = self._project(self._string(payload["project"], "project"))
        profile_key = self._string(payload["profile"], "profile")
        profile = projects._profile_path(project_dir, profile_key)
        submitted = payload["files"]
        changed_only = payload.get("changed_only", False)
        if type(changed_only) is not bool:
            raise ValueError("changed_only must be a boolean.")
        if not isinstance(submitted, list) or not submitted or len(submitted) > projects.MAX_WORKSPACE_ENTRIES:
            raise ValueError(f"files must be a non-empty list of at most {projects.MAX_WORKSPACE_ENTRIES} files.")

        known = {path.as_posix(): profile / path for path in projects.profile_files(profile)}
        edits: list[tuple[Path, str, bytes]] = []
        seen: set[str] = set()
        edited_size = (profile / "profile.json").stat().st_size
        count = len(known) + 1
        projects.check_workspace_size(edited_size, edited_size, count)
        for entry in submitted:
            if not isinstance(entry, dict) or not all(field in entry for field in ("path", "text", "sha256")):
                raise ValueError("Each file must include path, text, and sha256.")
            relative_name = self._string(entry["path"], "file path")
            if relative_name not in known:
                raise ValueError("Only existing profile files may be saved.")
            projects.workspace_path_parts(relative_name)
            identity = relative_name.casefold()
            if identity in seen:
                raise ValueError("Duplicate file paths are not allowed.")
            seen.add(identity)
            text = entry["text"]
            expected_hash = entry["sha256"]
            if not isinstance(text, str) or not isinstance(expected_hash, str) or not re_full_sha256(expected_hash):
                raise ValueError("File text and a valid sha256 value are required.")
            try:
                new_bytes = text.encode("utf-8", errors="strict")
            except UnicodeError as error:
                raise ValueError(f"File is not valid UTF-8 text: {relative_name}") from error
            edited_size += len(new_bytes)
            projects.check_workspace_size(len(new_bytes), edited_size, count)
            edits.append((known[relative_name], expected_hash.lower(), new_bytes))
        edited_paths = {path for path, _revision, _text in edits}
        for path in known.values():
            if path not in edited_paths:
                size = path.stat().st_size
                edited_size += size
                projects.check_workspace_size(size, edited_size, count)
        profile_text.replace(profile, edits)
        if changed_only:
            return [{"path": path.relative_to(profile).as_posix(), "sha256": hashlib.sha256(raw).hexdigest()}
                    for path, _revision, raw in edits]
        return self._profile({"project": payload["project"], "profile": profile_key})

    def _inspect(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._require_fields(payload, ("bar_root",))
        root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
        found = discovery.discover(root)
        readiness = {
            engine: list(discovery.engine_readiness(found, engine))
            for engine in found.engines
        }
        return {
            "root": str(found.root),
            "data": str(found.data),
            "engines": list(found.engines),
            "active_engine": found.active_engine,
            "active_engine_message": found.active_engine_message,
            "game_directory": str(found.game_directory) if found.game_directory else None,
            "readiness": readiness,
        }

    def _install(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "confirm" in payload:
            raise ValueError("The confirm boolean is no longer supported; send confirmations.")
        self._require_fields(payload, ("project", "bar_root", "engine", "confirmations"))
        project_dir = self._project(self._string(payload["project"], "project"))
        bar_root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
        engine = self._string(payload["engine"], "engine")
        confirmations = payload["confirmations"]
        if (not isinstance(confirmations, list) or len(confirmations) > 16
                or any(not isinstance(message, str) or len(message) > 4096 for message in confirmations)):
            raise ValueError("confirmations must be a list of at most 16 exact prompt strings.")
        found = discovery.discover(bar_root)
        if engine not in found.engines:
            raise ValueError("Selected engine is not installed.")
        accepted = set(confirmations)

        def confirm(message: str) -> bool:
            if message not in accepted:
                raise ConfirmationRequired(message)
            return True

        try:
            result = installation.install(project_dir, found.data, engine, confirm)
        except ConfirmationRequired as challenge:
            return {"confirmation": challenge.message}
        short_name, _name, _default = installation._metadata(project_dir)
        cache_updated = False
        try:
            cache_updated = self.server.match_service.sync_project_ais(
                bar_root, engine, short_name, result.entries, result.removed_versions,
            )
        except (MatchError, SettingsError, installation.InstallationError):
            cache_updated = False
        return {
            "path": str(result.path),
            "project": project_dir.name,
            "engine": engine,
            "changed": result.changed,
            "cache_updated": cache_updated,
        }

    def _install_status(self, project_key: str) -> dict[str, Any]:
        project_dir = self._project(self._string(project_key, "project"))
        configured = load_settings(self.server.settings_path)
        if configured is None:
            return {
                "installed": False,
                "managed": False,
                "status": "not_configured",
                "target": None,
                "message": "No BAR installation configured.",
            }
        try:
            found = discovery.discover(Path(configured.bar_root).expanduser())
            if configured.engine not in found.engines:
                return {
                    "installed": False,
                    "managed": False,
                    "status": "not_configured",
                    "target": None,
                    "message": f"Configured engine {configured.engine!r} is not installed.",
                }
            result = installation.inspect_status(project_dir, found.data, configured.engine)
            try:
                attached = native_runtime.attached(project_dir)
            except (OSError, projects.ProjectError):
                attached = None
            has_cpp = cpp_workspace.enabled(project_dir)
            has_rust = rust_workspace.enabled(project_dir)
            rebuild_language = "rust" if has_rust and not has_cpp else ("cpp" if has_cpp and not has_rust else None)
            result.update(
                selected_engine=configured.engine,
                runtime_engine=attached.engine if attached is not None else None,
                runtime_engine_installed=bool(attached is not None and attached.engine in found.engines),
                supported_build_engines=list(native_build.supported_engines()),
                can_rebuild=bool(rebuild_language and configured.engine in native_build.SUPPORTED_ENGINES),
                rebuild_language=rebuild_language,
            )
            return result
        except discovery.DiscoveryError as error:
            return {
                "installed": False,
                "managed": False,
                "status": "not_configured",
                "target": None,
                "message": str(error),
            }

    def _remove(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "confirm" in payload:
            raise ValueError("The confirm boolean is no longer supported; send confirmations.")
        self._require_fields(payload, ("project", "bar_root", "engine", "confirmations"))
        short_name = self._string(payload["project"], "project")
        version = self._string(payload["version"], "version") if "version" in payload else None
        bar_root = Path(self._string(payload["bar_root"], "bar_root")).expanduser()
        engine = self._string(payload["engine"], "engine")
        confirmations = payload["confirmations"]
        if (not isinstance(confirmations, list) or len(confirmations) > 16
                or any(not isinstance(message, str) or len(message) > 4096 for message in confirmations)):
            raise ValueError("confirmations must be a list of at most 16 exact prompt strings.")
        found = discovery.discover(bar_root)
        if engine not in found.engines:
            raise ValueError("Selected engine is not installed.")
        accepted = set(confirmations)

        def confirm(message: str) -> bool:
            if message not in accepted:
                raise ConfirmationRequired(message)
            return True

        try:
            versions = (version,) if version is not None else installation.installed_versions(found.data, engine, short_name)
            if version is None:
                target = installation.remove_installed(short_name, found.data, engine, confirm)
            else:
                target = installation.remove_installed(short_name, found.data, engine, confirm, version=version)
        except ConfirmationRequired as challenge:
            return {"confirmation": challenge.message}
        cache_updated = False
        try:
            for installed in versions or (installation.VERSION,):
                cache_updated |= self.server.match_service.sync_removed_ai(bar_root, engine, short_name, installed)
        except (MatchError, SettingsError, installation.InstallationError):
            cache_updated = False
        return {"path": str(target), "project": short_name, "engine": engine, "cache_updated": cache_updated}

    def _unit_icon_catalog_game(self) -> str:
        try:
            catalog = self.server.match_service.latest_catalog()
        except (MatchError, installation.InstallationError):
            return ""
        return catalog["game"] if catalog else ""

    def _save_settings(self, payload: dict[str, Any]) -> dict[str, str]:
        self._require_fields(payload, ("bar_root", "engine"))
        bar_root = self._string(payload["bar_root"], "bar_root")
        engine = self._string(payload["engine"], "engine")
        found = discovery.discover(Path(bar_root).expanduser())
        if engine not in found.engines:
            raise ValueError("Selected engine is not installed.")
        missing = discovery.engine_readiness(found, engine)
        if missing:
            raise ValueError("Selected engine is not ready: " + "; ".join(missing))
        saved = Settings(str(found.root), engine)
        save_settings(self.server.settings_path, saved)
        unit_icons.clear_icon_cache()
        return {"bar_root": saved.bar_root, "engine": saved.engine}

    @staticmethod
    def _path_has_link(root: Path, path: Path) -> bool:
        try:
            relative = path.relative_to(root)
        except ValueError:
            return True
        current = root
        if _is_link(current):
            return True
        for part in relative.parts:
            current = current / part
            if _is_link(current):
                return True
        return False


def _is_link(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or (is_junction is not None and is_junction())


def re_full_sha256(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdefABCDEF" for char in value)


def serve(*, port: int = 0, no_browser: bool = False) -> None:
    server = StudioServer(("127.0.0.1", port))
    url = f"http://127.0.0.1:{server.server_port}/"
    print(url, flush=True)
    if not no_browser:
        threading.Timer(0.25, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the local BAR AI web editor.")
    parser.add_argument("--port", type=int, default=0, help="loopback port (default: random)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    serve(port=args.port, no_browser=args.no_browser)


if __name__ == "__main__":
    main()

"""Build (when needed) a Rust Studio AI project's DLL, install it into BAR, and sync Studio cache."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import threading
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import (  # noqa: E402
    discovery,
    installation,
    native_build,
    native_runtime,
    projects,
    rust_build,
    rust_workspace,
    settings,
    studio_matches,
)
from tools_for_ai_support.install_ai_dll import _sync_bar_presets, _tail_lines  # noqa: E402


def _build_rust(
    project: Path,
    build_root: Path,
    log_path: Path,
    *,
    engine: str,
    fast: bool = False,
) -> tuple[native_runtime.Runtime, float]:
    target = native_build.resolve_engine(engine)
    build_root.mkdir(parents=True, exist_ok=True)
    if projects._is_link(build_root):
        raise projects.ProjectError(f"Native build storage cannot be a link: {build_root}")

    contents = rust_workspace.capture(project)
    source_url, source_revision = rust_workspace.source_provenance(project)

    with tempfile.TemporaryDirectory(prefix=".rust-cli-", dir=build_root) as temporary:
        scratch = Path(temporary)
        archive = scratch / "source.zip"
        rust_workspace.write_snapshot(contents, archive)
        del contents

        source_runtime = native_runtime.create_bundle(
            scratch / "runtime",
            engine=target.engine,
            recipe=rust_build.RECIPE,
            source=archive,
            source_url=source_url,
            source_revision=source_revision,
        )
        output = scratch / "built.dll"
        mode_label = "fast (opt-level=2, no LTO)" if fast else "release"
        print(f"Building {project.name} Rust DLL [{mode_label}] via local Cargo (log: {log_path})...", flush=True)
        started = time.monotonic()
        cache_name = "shared-fast" if fast else "shared"
        try:
            receipt = rust_build.build(
                source_runtime,
                output,
                log_path,
                stop=threading.Event(),
                target_cache=build_root / "rust-target" / cache_name,
                stage_dir=build_root / "rust-stage" / project.name,
                fast=fast,
            )
        except (projects.ProjectError, native_build.BuildCancelled, native_build.BuildError, OSError) as error:
            tail = _tail_lines(log_path)
            if tail:
                print("--- Build log tail ---", file=sys.stderr)
                print(tail, file=sys.stderr)
            raise error
        elapsed = time.monotonic() - started

        receipt["source_kind"] = native_runtime.RUST_SOURCE_KIND
        completed = native_runtime.create_bundle(
            scratch / "completed",
            engine=source_runtime.engine,
            recipe=source_runtime.recipe,
            dll=output,
            source=source_runtime.source,
            source_url=source_runtime.source_url,
            source_revision=source_runtime.source_revision,
            build=receipt,
        )
        native_runtime.set_runtime(project, completed.path)
        updated = native_runtime.attached(project)
        if updated is None:
            raise projects.ProjectError("Built native runtime could not be attached to the project.")
        return updated, elapsed


def _prune_build_logs(build_root: Path, project_name: str, keep_logs: int) -> int:
    if keep_logs < 1:
        return 0
    logs = sorted(
        build_root.glob(f"cli-{project_name}-rust-*.log"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for old in logs[keep_logs:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a Rust Studio AI project, install into BAR, and sync cache.")
    parser.add_argument("project", help="Studio project folder / short name (e.g. Zathras).")
    parser.add_argument("--fast", action="store_true", help="Fast inner-loop build (opt-level=2, no LTO, 16 codegen units).")
    parser.add_argument("--keep-logs", type=int, default=5, help="Keep only the newest N build logs (default 5).")
    parser.add_argument("--no-sync-presets", action="store_true", help="Do not update optionsPresets.json.")
    parser.add_argument("--allow-confirm", action="store_true", help="Allow overwriting modified/unmanaged AI files.")
    args = parser.parse_args(argv)
    if args.keep_logs < 1:
        parser.error("--keep-logs must be >= 1")

    project = projects.project_path(REPO_ROOT / "projects", args.project)
    loaded = settings.load_settings(REPO_ROOT / "data" / "settings.json")
    if loaded is None or not loaded.bar_root or not loaded.engine:
        print("Error: data/settings.json must define bar_root and engine.", file=sys.stderr)
        return 1
    bar_root = Path(loaded.bar_root)
    engine = loaded.engine
    selected = discovery.discover(bar_root)

    if not rust_workspace.enabled(project):
        print(f"Error: Project {project.name!r} does not have a rust/ folder.", file=sys.stderr)
        return 1

    build_root = REPO_ROOT / "data" / "native-builds"
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = build_root / f"cli-{project.name}-rust-{timestamp}.log"
    runtime, elapsed = _build_rust(project, build_root, log_path, engine=engine, fast=args.fast)
    _prune_build_logs(build_root, project.name, args.keep_logs)

    def confirm(msg: str) -> bool:
        if args.allow_confirm:
            return True
        raise installation.InstallationError(f"Unexpected confirmation prompt: {msg}")

    res = installation.install(project, selected.data, engine, confirm)
    status = installation.inspect_status(project, selected.data, engine)
    svc = studio_matches.MatchService(REPO_ROOT)
    synced = svc.sync_project_ais(bar_root, engine, project.name, res.entries, res.removed_versions)

    version = res.entries[0]["version"] if res.entries else ""
    updated_presets = []
    if not args.no_sync_presets and version:
        updated_presets = _sync_bar_presets(selected.data, project.name, version)

    print(f"Project:   {project.name}")
    print(f"Engine:    {engine}")
    print(f"Version:   {version}")
    print(f"BuildTime: {elapsed:.1f}s ({'fast' if args.fast else 'release'})")
    print(f"SourceSHA: {runtime.source_sha256}")
    print(f"DLL SHA:   {runtime.dll_sha256}")
    print(f"Installed: {res.path} (changed={res.changed})")
    print(f"Status:    {status['status']} - {status['message']}")
    print(f"Synced:    {synced}")
    if status.get("pinned_versions"):
        print(f"Pinned:    {', '.join(status['pinned_versions'])}")
    if updated_presets:
        print(f"Presets:   updated {', '.join(updated_presets)}")
    if res.removed_versions:
        print(f"Removed:   {', '.join(res.removed_versions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

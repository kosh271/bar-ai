"""Build (when needed) and install a Studio AI project's native DLL into BAR."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import (  # noqa: E402
    cpp_workspace,
    installation,
    native_build,
    native_runtime,
    projects,
    settings,
)


def _tail_lines(path: Path, count: int = 80) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-count:])


def _resolve_settings(
    repo_root: Path, engine_override: str | None, bar_root_override: str | None
) -> tuple[Path, str]:
    loaded = settings.load_settings(repo_root / "data" / "settings.json")
    bar_root_value = bar_root_override or (loaded.bar_root if loaded is not None else "")
    engine_value = engine_override or (loaded.engine if loaded is not None else "")
    if not bar_root_value or not engine_value:
        raise settings.SettingsError(
            "BAR root and engine are required. Configure them in data/settings.json "
            "or pass --bar-root and --engine."
        )
    return Path(bar_root_value), engine_value


def _needs_cpp_build(
    project: Path,
    engine: str,
    runtime: native_runtime.Runtime | None,
    *,
    install_only: bool,
    force_build: bool,
) -> bool:
    if install_only:
        return False
    if not cpp_workspace.enabled(project):
        if force_build:
            raise projects.ProjectError(f"Project {project.name!r} does not have a cpp/ folder to build.")
        return False
    if force_build:
        return True
    if runtime is None or runtime.dll is None or runtime.source is None:
        return True
    if runtime.engine != engine:
        return True
    return not cpp_workspace.matches_source_archive(project, runtime.source)


def _build_cpp(
    project: Path,
    engine: str,
    build_root: Path,
    log_path: Path,
) -> native_runtime.Runtime:
    if engine != native_build.ENGINE:
        raise projects.ProjectError(
            f"The managed Recoil C++ build recipe targets {native_build.ENGINE}, "
            f"but engine {engine!r} was requested."
        )
    build_root.mkdir(parents=True, exist_ok=True)
    if projects._is_link(build_root):
        raise projects.ProjectError(f"Native build storage cannot be a link: {build_root}")
    if projects._is_link(log_path):
        raise projects.ProjectError(f"Build log path cannot be a link: {log_path}")

    contents = cpp_workspace.capture(project)
    source_url, source_revision = cpp_workspace.source_provenance(project)

    with tempfile.TemporaryDirectory(prefix=".staging-", dir=build_root) as temporary:
        scratch = Path(temporary)
        archive = scratch / "source.zip"
        cpp_workspace.write_snapshot(contents, archive)
        del contents

        source_runtime = native_runtime.create_bundle(
            scratch / "runtime",
            engine=native_build.ENGINE,
            recipe=native_build.RECIPE,
            source=archive,
            source_url=source_url,
            source_revision=source_revision,
        )
        output = scratch / "built.dll"
        print(f"Building {project.name} C++ DLL via managed Recoil Docker recipe (log: {log_path})...")
        try:
            receipt = native_build.build(
                source_runtime,
                output,
                log_path,
                stop=threading.Event(),
                managed=True,
                image_cache=build_root / "images",
            )
        except (projects.ProjectError, native_build.BuildCancelled, OSError) as error:
            tail = _tail_lines(log_path)
            if tail:
                print("--- Build log tail ---", file=sys.stderr)
                print(tail, file=sys.stderr)
            raise error

        receipt.update(source_kind=native_runtime.CPP_SOURCE_KIND)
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
        return updated


def _sync_bar_presets(bar_data: Path, short_name: str, version: str) -> list[str]:
    presets_path = bar_data / "optionsPresets.json"
    if not presets_path.exists():
        return []
    if projects._is_link(bar_data) or projects._is_link(presets_path):
        raise installation.InstallationError(f"BAR preset path cannot be a link: {presets_path}")

    data = json.loads(presets_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return []

    updated_presets: list[str] = []
    for preset_name, preset in data.items():
        if not isinstance(preset, dict):
            continue
        bots = preset.get("Bots")
        if not isinstance(bots, dict):
            continue
        preset_changed = False
        for bot in bots.values():
            if isinstance(bot, dict) and bot.get("aiLib") == short_name and bot.get("aiVersion") != version:
                bot["aiVersion"] = version
                preset_changed = True
        if preset_changed:
            updated_presets.append(str(preset_name))

    if not updated_presets:
        return []

    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=presets_path.parent, delete=False, suffix=".tmp"
        ) as output:
            temporary = output.name
            json.dump(data, output, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, presets_path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    return sorted(updated_presets)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build (when C++ sources changed or --force-build is passed) and install "
            "a BAR AI Studio project's native SkirmishAI.dll and profiles into BAR."
        )
    )
    parser.add_argument("project", help="Studio project folder / short name (e.g. Zathras).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--install-only",
        action="store_true",
        help="Skip C++ source checking/building and install the currently attached runtime.",
    )
    mode.add_argument(
        "--force-build",
        action="store_true",
        help="Rebuild cpp/ with the managed Recoil Docker recipe before installing.",
    )
    parser.add_argument("--engine", help="Recoil engine folder override (defaults to data/settings.json).")
    parser.add_argument("--bar-root", help="BAR installation root override (defaults to data/settings.json).")
    parser.add_argument("--log", help="Optional path for the native build log file.")
    parser.add_argument(
        "--no-sync-presets",
        action="store_true",
        help="Do not update matching AI versions in BAR's optionsPresets.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        project = projects.project_path(REPO_ROOT / "projects", args.project)
        bar_root, engine = _resolve_settings(REPO_ROOT, args.engine, args.bar_root)

        runtime = native_runtime.attached(project)
        build_status = "skipped (install-only)" if args.install_only else "skipped (no cpp folder)"
        if _needs_cpp_build(
            project,
            engine,
            runtime,
            install_only=args.install_only,
            force_build=args.force_build,
        ):
            build_root = REPO_ROOT / "data" / "native-builds"
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            log_path = Path(args.log) if args.log else build_root / f"cli-{project.name}-{timestamp}.log"
            runtime = _build_cpp(project, engine, build_root, log_path)
            build_status = f"rebuilt (log: {log_path})"
        elif not args.install_only and cpp_workspace.enabled(project):
            build_status = "up-to-date (cpp matches attached runtime)"

        result = installation.install(project, bar_root / "data", engine, lambda _prompt: True)
        versions = ", ".join(entry.get("version", "") for entry in result.entries) or "(none)"

        updated_presets: list[str] = []
        if not args.no_sync_presets and result.entries:
            short_name = result.entries[0].get("short_name", project.name)
            version = result.entries[0].get("version", "")
            if version:
                updated_presets = _sync_bar_presets(bar_root / "data", short_name, version)

        if args.no_sync_presets:
            preset_status = "skipped (--no-sync-presets)"
        elif updated_presets:
            preset_status = f"updated {', '.join(updated_presets)}"
        else:
            preset_status = "up-to-date"

        print(f"Project:   {project.name}")
        print(f"Engine:    {engine}")
        print(f"Build:     {build_status}")
        if runtime is not None and runtime.dll_sha256:
            print(f"DLL SHA:   {runtime.dll_sha256}")
        print(f"Installed: {result.path}")
        print(f"Version:   {versions}")
        print(f"Changed:   {result.changed}")
        print(f"Presets:   {preset_status}")
        if result.removed_versions:
            print(f"Removed:   {', '.join(result.removed_versions)}")
        return 0
    except (
        projects.ProjectError,
        installation.InstallationError,
        settings.SettingsError,
        native_build.BuildCancelled,
        json.JSONDecodeError,
        OSError,
        ValueError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

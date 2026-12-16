"""Detect and migrate legacy per-profile C++ and native DLL project layouts."""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import cpp_workspace, native_runtime, project_history, projects

BACKUP_CHECKPOINT_DESCRIPTION = "Pre-migration backup (legacy per-profile C++/DLL layout)"

_ACTIONS = frozenset({
    "auto_upgrade",
    "clean_receipt",
    "promote_cpp",
    "remove_profile_cpp",
    "promote_runtime",
    "remove_profile_runtime",
    "clear_stock_override",
    "split_profile",
})


def _find_children(parent: Path, name: str) -> list[Path]:
    if projects._is_link(parent) or not parent.is_dir():
        return []
    target = name.casefold()
    return sorted((child for child in parent.iterdir() if child.name.casefold() == target), key=lambda p: p.name)


def _read_raw_json(path: Path, max_bytes: int) -> dict[str, Any] | None:
    if projects._is_link(path) or not path.is_file():
        return None
    try:
        if path.lstat().st_size > max_bytes:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _inspect_project_receipt(project: Path) -> dict[str, Any] | None:
    slots = native_runtime._runtime_slots(project)
    if len(slots) != 1:
        return None
    runtime_dir = slots[0]
    if projects._is_link(runtime_dir) or not runtime_dir.is_dir():
        return None
    data = _read_raw_json(runtime_dir / native_runtime.MANIFEST, native_runtime.MAX_MANIFEST_BYTES)
    if data is None:
        return None
    build = data.get("build")
    if not isinstance(build, dict) or "source_profile" not in build:
        return None
    cleaned_build = {key: value for key, value in build.items() if key != "source_profile"}
    cleaned = {**data, "build": cleaned_build}
    try:
        native_runtime._manifest_value(cleaned, runtime_dir)
        valid = True
    except projects.ProjectError:
        valid = False
    raw_profile = build.get("source_profile", "")
    source_profile = raw_profile if isinstance(raw_profile, str) else str(raw_profile)
    return {
        "source_profile": source_profile,
        "valid_without_source_profile": valid,
    }


def _inspect_profile_runtime(slot: Path) -> dict[str, Any]:
    is_link = projects._is_link(slot)
    if is_link:
        return {"link": True, "engine": "", "has_dll": False, "has_source": False,
                "error": "Native runtime cannot be a link."}
    if not slot.is_dir():
        return {"link": False, "engine": "", "has_dll": False, "has_source": False,
                "error": "Native runtime must be a regular folder."}
    manifest = slot / native_runtime.MANIFEST
    if projects._is_link(manifest) or not manifest.is_file():
        return {"link": False, "engine": "", "has_dll": False, "has_source": False,
                "error": "Missing or linked runtime.json."}
    try:
        if manifest.lstat().st_size > native_runtime.MAX_MANIFEST_BYTES:
            return {"link": False, "engine": "", "has_dll": False, "has_source": False,
                    "error": "Native runtime manifest exceeds size limit."}
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        return {"link": False, "engine": "", "has_dll": False, "has_source": False,
                "error": f"Cannot read native runtime manifest: {error}"}
    engine = str(data.get("engine", "")) if isinstance(data, dict) else ""
    has_dll = isinstance(data, dict) and bool(data.get("dll_sha256")) and (slot / native_runtime.DLL).is_file()
    has_source = isinstance(data, dict) and bool(data.get("source_sha256")) and (slot / native_runtime.SOURCE).is_file()
    try:
        runtime = native_runtime._manifest_value(data, slot)
        actual_names = {path.name for path in slot.iterdir()}
        expected_names = {path.name for path in runtime.files()}
        if actual_names != expected_names:
            raise projects.ProjectError("Native runtime contents do not match its manifest.")
        error_text = ""
    except (OSError, projects.ProjectError) as error:
        error_text = str(error)
    return {
        "link": False,
        "engine": engine,
        "has_dll": has_dll,
        "has_source": has_source,
        "error": error_text,
    }


def inspect_project(project: Path) -> dict[str, Any] | None:
    """Return a structured summary of legacy per-profile C++/DLL layout items, or None if clean."""
    if projects._is_link(project) or not project.is_dir():
        return None
    has_project_cpp = bool(_find_children(project, cpp_workspace.DIRECTORY))
    has_project_runtime = bool(native_runtime._runtime_slots(project))
    legacy_receipt = _inspect_project_receipt(project)

    profile_cpp: list[dict[str, Any]] = []
    profile_runtimes: list[dict[str, Any]] = []
    stock_overrides: list[dict[str, Any]] = []

    try:
        profiles = sorted(projects.list_profiles(project, issues=[]), key=lambda item: item[0].casefold())
    except projects.ProjectError:
        return None

    for key, label in profiles:
        try:
            profile_dir = projects._profile_path(project, key)
        except projects.ProjectError:
            continue

        for slot in _find_children(profile_dir, cpp_workspace.DIRECTORY):
            profile_cpp.append({
                "key": key,
                "name": label,
                "path": f"profiles/{key}/{slot.name}",
                "link": projects._is_link(slot),
            })

        rt_slots = native_runtime._runtime_slots(profile_dir)
        if rt_slots:
            first = rt_slots[0]
            info = _inspect_profile_runtime(first)
            if len(rt_slots) > 1 and not info["error"]:
                info["error"] = "Multiple runtime folders exist inside this profile."
            profile_runtimes.append({
                "key": key,
                "name": label,
                "path": f"profiles/{key}/{first.name}",
                **info,
            })

        raw_profile = _read_raw_json(profile_dir / "profile.json", projects.MAX_WORKSPACE_FILE_BYTES)
        if raw_profile is not None and "native" in raw_profile:
            stock_overrides.append({
                "key": key,
                "name": label,
                "path": f"profiles/{key}/profile.json",
                "value": str(raw_profile["native"]),
            })

    if not legacy_receipt and not profile_cpp and not profile_runtimes and not stock_overrides:
        return None

    cpp_dir_ok = all(
        not item["link"] and (project / item["path"]).is_dir()
        for item in profile_cpp
    )
    can_auto_upgrade = (
        len(profile_cpp) <= 1
        and (not profile_cpp or not has_project_cpp)
        and cpp_dir_ok
        and len(profile_runtimes) <= 1
        and (not profile_runtimes or not has_project_runtime)
        and not any(item["link"] or item["error"] for item in profile_runtimes)
        and (legacy_receipt is None or legacy_receipt["valid_without_source_profile"])
        and (not stock_overrides or (not has_project_runtime and not profile_runtimes))
    )

    auto_upgrade_steps: list[str] = []
    if can_auto_upgrade:
        if legacy_receipt is not None:
            auto_upgrade_steps.append("Remove legacy build.source_profile from runtime/runtime.json")
        if profile_cpp:
            auto_upgrade_steps.append(f"Move {profile_cpp[0]['path']} to {cpp_workspace.DIRECTORY}")
        if profile_runtimes:
            auto_upgrade_steps.append(f"Move {profile_runtimes[0]['path']} to {native_runtime.RUNTIME_DIR}")
        for item in stock_overrides:
            auto_upgrade_steps.append(f"Remove legacy native override from {item['path']}")

    return {
        "has_project_cpp": has_project_cpp,
        "has_project_runtime": has_project_runtime,
        "legacy_receipt": legacy_receipt,
        "profile_cpp": profile_cpp,
        "profile_runtimes": profile_runtimes,
        "stock_overrides": stock_overrides,
        "can_auto_upgrade": can_auto_upgrade,
        "auto_upgrade_steps": auto_upgrade_steps,
    }


def _backup_checkpoint(project: Path) -> tuple[str | None, str | None]:
    try:
        project_history.ensure(project)
        commit_id = project_history.checkpoint(project, BACKUP_CHECKPOINT_DESCRIPTION)
        return commit_id, None
    except project_history.HistoryError as error:
        if "no saved project changes to checkpoint" in str(error).casefold():
            return None, None
        return None, str(error)
    except OSError as error:
        return None, str(error)


def _delete_stage(stage: Path) -> None:
    try:
        projects._delete_tree(stage)
    except (OSError, projects.ProjectError) as error:
        logging.getLogger(__name__).warning("Migration succeeded, but Studio could not remove %s: %s", stage, error)


def _clean_receipt(project: Path) -> str:
    slots = native_runtime._runtime_slots(project)
    if len(slots) != 1 or slots[0].name != native_runtime.RUNTIME_DIR or projects._is_link(slots[0]):
        raise projects.ProjectError("Project does not have a regular runtime folder to update.")
    runtime_dir = slots[0]
    manifest = runtime_dir / native_runtime.MANIFEST
    if projects._is_link(manifest) or not manifest.is_file():
        raise projects.ProjectError("Missing or linked runtime.json.")
    if manifest.lstat().st_size > native_runtime.MAX_MANIFEST_BYTES:
        raise projects.ProjectError("runtime.json exceeds its size limit.")
    original_bytes = manifest.read_bytes()
    try:
        data = json.loads(original_bytes.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as error:
        raise projects.ProjectError(f"Cannot read runtime.json: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("build"), dict) or "source_profile" not in data["build"]:
        raise projects.ProjectError("This runtime does not have a legacy source_profile receipt.")
    cleaned = {**data, "build": {k: v for k, v in data["build"].items() if k != "source_profile"}}
    native_runtime._manifest_value(cleaned, runtime_dir)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=runtime_dir) as temporary:
        staged = Path(temporary) / native_runtime.MANIFEST
        staged.write_text(json.dumps(cleaned, indent=2) + "\n", encoding="utf-8")
        staged.replace(manifest)
    try:
        native_runtime.read(runtime_dir)
    except (OSError, projects.ProjectError):
        manifest.write_bytes(original_bytes)
        raise
    return "Removed legacy build.source_profile from runtime/runtime.json."


def _validated_profile_cpp(profile_dir: Path, profile_key: str) -> Path:
    slots = _find_children(profile_dir, cpp_workspace.DIRECTORY)
    if not slots:
        raise projects.ProjectError(f"Profile {profile_key!r} does not have a legacy cpp folder.")
    if len(slots) != 1 or projects._is_link(slots[0]) or not slots[0].is_dir():
        raise projects.ProjectError(f"Legacy cpp folder in profile {profile_key!r} must be a single regular folder.")
    cpp_workspace.source_files(slots[0])
    return slots[0]


def _promote_cpp(project: Path, profile_key: str, *, replace: bool) -> str:
    profile_dir = projects._profile_path(project, profile_key)
    source = _validated_profile_cpp(profile_dir, profile_key)
    existing = _find_children(project, cpp_workspace.DIRECTORY)
    if existing:
        if not replace:
            raise projects.ProjectError("This AI project already has a cpp folder. Confirm replacing it first.")
        if len(existing) != 1 or any(projects._is_link(item) for item in existing):
            raise projects.ProjectError("Existing AI cpp folder is invalid or contains links.")
    destination = project / cpp_workspace.DIRECTORY
    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=project))
    saved = stage / "previous"
    moved_existing = False
    moved_new = False
    retain_for_recovery = False
    try:
        if existing:
            cpp_workspace._rename_directory(existing[0], saved)
            moved_existing = True
        cpp_workspace._rename_directory(source, destination)
        moved_new = True
    except (OSError, projects.ProjectError) as error:
        try:
            if moved_new and destination.exists():
                cpp_workspace._rename_directory(destination, source)
            if moved_existing and saved.exists():
                cpp_workspace._rename_directory(saved, existing[0])
        except OSError as rollback:
            retain_for_recovery = True
            raise projects.ProjectError(
                f"Could not restore cpp folders after an error. Recovery files are in {stage}: {rollback}",
            ) from error
        raise
    finally:
        if not retain_for_recovery and not moved_new:
            _delete_stage(stage)
    _delete_stage(stage)
    return f"Moved profiles/{profile_key}/{source.name} to {cpp_workspace.DIRECTORY}."


def _remove_profile_cpp(project: Path, profile_key: str, *, confirm: bool) -> str:
    if not confirm:
        raise projects.ProjectError("Confirm removing the legacy profile cpp folder first.")
    profile_dir = projects._profile_path(project, profile_key)
    slots = _find_children(profile_dir, cpp_workspace.DIRECTORY)
    if not slots:
        raise projects.ProjectError(f"Profile {profile_key!r} does not have a legacy cpp folder.")
    if any(projects._is_link(slot) for slot in slots):
        raise projects.ProjectError("Legacy cpp path cannot be a link.")
    for slot in slots:
        projects._delete_tree(slot)
    return f"Removed legacy cpp folder from profile {profile_key!r}."


def _validated_profile_runtime(profile_dir: Path, profile_key: str) -> tuple[Path, native_runtime.Runtime]:
    slots = native_runtime._runtime_slots(profile_dir)
    if not slots:
        raise projects.ProjectError(f"Profile {profile_key!r} does not have a legacy runtime folder.")
    if len(slots) != 1 or projects._is_link(slots[0]):
        raise projects.ProjectError(f"Legacy runtime in profile {profile_key!r} must be a single regular folder.")
    return slots[0], native_runtime.read(slots[0], verify_source_crc=True)


def _promote_runtime(project: Path, profile_key: str, *, replace: bool) -> str:
    profile_dir = projects._profile_path(project, profile_key)
    source_slot, incoming = _validated_profile_runtime(profile_dir, profile_key)
    existing = native_runtime._runtime_slots(project)
    if existing:
        if not replace:
            raise projects.ProjectError("This AI project already has a native runtime. Confirm replacing it first.")
        if len(existing) != 1 or any(projects._is_link(item) for item in existing):
            raise projects.ProjectError("Existing AI runtime path is invalid or contains links.")

    destination = project / native_runtime.RUNTIME_DIR
    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=project))
    staged = stage / native_runtime.RUNTIME_DIR
    saved = stage / "previous"
    moved_existing = False
    moved_new = False
    retain_for_recovery = False
    try:
        native_runtime.copy_bundle(incoming, staged)
        if existing:
            cpp_workspace._rename_directory(existing[0], saved)
            moved_existing = True
        cpp_workspace._rename_directory(staged, destination)
        moved_new = True
    except (OSError, projects.ProjectError) as error:
        try:
            if moved_new and destination.exists():
                cpp_workspace._rename_directory(destination, staged)
            if moved_existing and saved.exists():
                cpp_workspace._rename_directory(saved, existing[0])
        except OSError as rollback:
            retain_for_recovery = True
            raise projects.ProjectError(
                f"Could not restore the native runtime after an error. Recovery files are in {stage}: {rollback}",
            ) from error
        raise
    finally:
        if not retain_for_recovery and not moved_new:
            _delete_stage(stage)

    projects._delete_tree(source_slot)
    _delete_stage(stage)
    return f"Moved profiles/{profile_key}/{source_slot.name} to {native_runtime.RUNTIME_DIR}."


def _remove_profile_runtime(project: Path, profile_key: str, *, confirm: bool) -> str:
    if not confirm:
        raise projects.ProjectError("Confirm removing the legacy profile runtime folder first.")
    profile_dir = projects._profile_path(project, profile_key)
    slots = native_runtime._runtime_slots(profile_dir)
    if not slots:
        raise projects.ProjectError(f"Profile {profile_key!r} does not have a legacy runtime folder.")
    if any(projects._is_link(slot) for slot in slots):
        raise projects.ProjectError("Legacy runtime path cannot be a link.")
    for slot in slots:
        projects._delete_tree(slot)
    return f"Removed legacy runtime folder from profile {profile_key!r}."


def _clear_stock_override(project: Path, profile_key: str) -> str:
    profile_dir = projects._profile_path(project, profile_key)
    metadata_path = profile_dir / "profile.json"
    raw = _read_raw_json(metadata_path, projects.MAX_WORKSPACE_FILE_BYTES)
    if raw is None or "native" not in raw:
        raise projects.ProjectError(f"Profile {profile_key!r} does not have a legacy native override.")
    cleaned = projects._read_metadata(metadata_path, ("name",))
    projects._replace_metadata(metadata_path, cleaned)
    return f"Removed legacy native override from profiles/{profile_key}/profile.json."


def _copy_validated_cpp(files: dict[str, Path], destination: Path) -> None:
    destination.mkdir()
    for relative, source_path in files.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, target)
    cpp_workspace.source_files(destination)


def _split_profile(
    projects_root: Path,
    project: Path,
    profile_key: str,
    *,
    name: str,
    remove_from_source: bool,
) -> tuple[str, dict[str, Any], str]:
    profile_dir = projects._profile_path(project, profile_key)
    new_name = name.strip()
    if not new_name:
        raise projects.ProjectError("Enter a name for the new AI project.")
    new_key = projects._key(new_name, project=True)
    projects.validate_deploy_name(new_key)
    projects_root.mkdir(parents=True, exist_ok=True)
    if any(child.name.casefold() == new_key.casefold() for child in projects_root.iterdir()):
        raise projects.ProjectError(f"{new_key!r} already exists in {projects_root}.")

    if remove_from_source:
        if len(projects.list_profiles(project, issues=[])) <= 1:
            raise projects.ProjectError("A project must keep at least one profile.")
        if projects.project_metadata(project)["default_profile"].casefold() == profile_key.casefold():
            raise projects.ProjectError("Choose another default profile before removing this one.")

    projects._files(profile_dir / "config", ".json")
    projects._files(profile_dir / "script", ".as")
    profile_meta = projects._read_metadata(profile_dir / "profile.json", ("name",))
    raw_profile = _read_raw_json(profile_dir / "profile.json", projects.MAX_WORKSPACE_FILE_BYTES)

    cpp_slots = _find_children(profile_dir, cpp_workspace.DIRECTORY)
    if len(cpp_slots) > 1 or any(projects._is_link(slot) for slot in cpp_slots):
        raise projects.ProjectError("Legacy cpp folder cannot be linked or duplicated.")
    cpp_dir = cpp_slots[0] if cpp_slots else None
    cpp_files = cpp_workspace.source_files(cpp_dir) if cpp_dir is not None else None

    rt_slots = native_runtime._runtime_slots(profile_dir)
    if len(rt_slots) > 1 or any(projects._is_link(slot) for slot in rt_slots):
        raise projects.ProjectError("Legacy runtime folder cannot be linked or duplicated.")
    rt_dir = rt_slots[0] if rt_slots else None
    rt_obj = native_runtime.read(rt_dir, verify_source_crc=True) if rt_dir is not None else None

    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=projects_root))
    moved = False
    try:
        staged = stage / new_key
        staged.mkdir()
        dest_profile = staged / "profiles" / profile_key
        dest_profile.mkdir(parents=True)
        shutil.copytree(profile_dir / "config", dest_profile / "config")
        shutil.copytree(profile_dir / "script", dest_profile / "script")
        projects._write_metadata(dest_profile / "profile.json", profile_meta)
        projects._write_metadata(staged / "project.json", {
            "name": new_name,
            "short_name": new_key,
            "default_profile": profile_key,
        })
        if cpp_files is not None:
            _copy_validated_cpp(cpp_files, staged / cpp_workspace.DIRECTORY)
        if rt_obj is not None:
            native_runtime.copy_bundle(rt_obj, staged / native_runtime.RUNTIME_DIR)
        if any(child.name.casefold() == new_key.casefold() for child in projects_root.iterdir()):
            raise projects.ProjectError(f"{new_key!r} already exists in {projects_root}.")
        destination = projects_root / new_key
        cpp_workspace._rename_directory(staged, destination)
        moved = True
    finally:
        if not moved:
            _delete_stage(stage)
    _delete_stage(stage)

    try:
        project_history.ensure(destination)
        history_error = None
    except (project_history.HistoryError, OSError) as error:
        history_error = str(error)

    removed_profile = ""
    if remove_from_source:
        projects.delete_profile(project, profile_key)
        removed_profile = profile_key
    else:
        if cpp_dir is not None:
            projects._delete_tree(cpp_dir)
        if rt_dir is not None:
            projects._delete_tree(rt_dir)
        if raw_profile is not None and "native" in raw_profile:
            projects._replace_metadata(profile_dir / "profile.json", profile_meta)

    created = {
        "key": new_key,
        "name": new_name,
        "profile": profile_key,
        "history_error": history_error,
    }
    action_note = "and removed it from the source project" if removed_profile else "and cleaned legacy items from the source profile"
    return f"Created new AI project {new_name!r} from profile {profile_key!r} {action_note}.", created, removed_profile


def _validate_migration_preconditions(
    projects_root: Path,
    project: Path,
    action: str,
    *,
    profile: str,
    replace: bool,
    confirm: bool,
    name: str,
    remove_from_source: bool,
) -> dict[str, Any] | None:
    if action not in _ACTIONS:
        raise projects.ProjectError(f"Unknown legacy migration action: {action}")
    if projects._is_link(projects_root) or projects._is_link(project) or not project.is_dir():
        raise projects.ProjectError("Projects and AI folders cannot be links.")

    if action == "auto_upgrade":
        status = inspect_project(project)
        if status is None:
            raise projects.ProjectError("This project does not have any legacy per-profile C++/DLL items to update.")
        if not status["can_auto_upgrade"]:
            raise projects.ProjectError("This project has multiple or conflicting legacy items; resolve them individually.")
        if status["legacy_receipt"]:
            slots = native_runtime._runtime_slots(project)
            if len(slots) != 1 or projects._is_link(slots[0]):
                raise projects.ProjectError("Project does not have a regular runtime folder to update.")
            native_runtime._manifest_value(
                {**(_read_raw_json(slots[0] / native_runtime.MANIFEST, native_runtime.MAX_MANIFEST_BYTES) or {}),
                 "build": {k: v for k, v in (
                     (_read_raw_json(slots[0] / native_runtime.MANIFEST, native_runtime.MAX_MANIFEST_BYTES) or {})
                     .get("build", {})
                 ).items() if k != "source_profile"}},
                slots[0],
            )
        if status["profile_cpp"]:
            _validated_profile_cpp(projects._profile_path(project, status["profile_cpp"][0]["key"]),
                                   status["profile_cpp"][0]["key"])
        if status["profile_runtimes"]:
            _validated_profile_runtime(projects._profile_path(project, status["profile_runtimes"][0]["key"]),
                                       status["profile_runtimes"][0]["key"])
        return status

    if action == "clean_receipt":
        slots = native_runtime._runtime_slots(project)
        if len(slots) != 1 or slots[0].name != native_runtime.RUNTIME_DIR or projects._is_link(slots[0]):
            raise projects.ProjectError("Project does not have a regular runtime folder to update.")
        data = _read_raw_json(slots[0] / native_runtime.MANIFEST, native_runtime.MAX_MANIFEST_BYTES)
        if data is None or not isinstance(data.get("build"), dict) or "source_profile" not in data["build"]:
            raise projects.ProjectError("This runtime does not have a legacy source_profile receipt.")
        return None

    if not profile:
        raise projects.ProjectError("Choose a profile for this migration action.")
    profile_dir = projects._profile_path(project, profile)

    if action == "promote_cpp":
        _validated_profile_cpp(profile_dir, profile)
        existing = _find_children(project, cpp_workspace.DIRECTORY)
        if existing and not replace:
            raise projects.ProjectError("This AI project already has a cpp folder. Confirm replacing it first.")
        if any(projects._is_link(item) for item in existing):
            raise projects.ProjectError("Existing AI cpp folder is invalid or contains links.")
    elif action == "remove_profile_cpp":
        if not confirm:
            raise projects.ProjectError("Confirm removing the legacy profile cpp folder first.")
        slots = _find_children(profile_dir, cpp_workspace.DIRECTORY)
        if not slots:
            raise projects.ProjectError(f"Profile {profile!r} does not have a legacy cpp folder.")
        if any(projects._is_link(slot) for slot in slots):
            raise projects.ProjectError("Legacy cpp path cannot be a link.")
    elif action == "promote_runtime":
        _validated_profile_runtime(profile_dir, profile)
        existing = native_runtime._runtime_slots(project)
        if existing and not replace:
            raise projects.ProjectError("This AI project already has a native runtime. Confirm replacing it first.")
        if len(existing) > 1 or any(projects._is_link(item) for item in existing):
            raise projects.ProjectError("Existing AI runtime path is invalid or contains links.")
    elif action == "remove_profile_runtime":
        if not confirm:
            raise projects.ProjectError("Confirm removing the legacy profile runtime folder first.")
        slots = native_runtime._runtime_slots(profile_dir)
        if not slots:
            raise projects.ProjectError(f"Profile {profile!r} does not have a legacy runtime folder.")
        if any(projects._is_link(slot) for slot in slots):
            raise projects.ProjectError("Legacy runtime path cannot be a link.")
    elif action == "clear_stock_override":
        raw = _read_raw_json(profile_dir / "profile.json", projects.MAX_WORKSPACE_FILE_BYTES)
        if raw is None or "native" not in raw:
            raise projects.ProjectError(f"Profile {profile!r} does not have a legacy native override.")
    elif action == "split_profile":
        new_name = name.strip()
        if not new_name:
            raise projects.ProjectError("Enter a name for the new AI project.")
        new_key = projects._key(new_name, project=True)
        projects.validate_deploy_name(new_key)
        if projects_root.exists() and any(child.name.casefold() == new_key.casefold() for child in projects_root.iterdir()):
            raise projects.ProjectError(f"{new_key!r} already exists in {projects_root}.")
        if remove_from_source:
            if len(projects.list_profiles(project, issues=[])) <= 1:
                raise projects.ProjectError("A project must keep at least one profile.")
            if projects.project_metadata(project)["default_profile"].casefold() == profile.casefold():
                raise projects.ProjectError("Choose another default profile before removing this one.")
        projects._files(profile_dir / "config", ".json")
        projects._files(profile_dir / "script", ".as")
        cpp_slots = _find_children(profile_dir, cpp_workspace.DIRECTORY)
        if len(cpp_slots) > 1 or any(projects._is_link(slot) for slot in cpp_slots):
            raise projects.ProjectError("Legacy cpp folder cannot be linked or duplicated.")
        if cpp_slots:
            cpp_workspace.source_files(cpp_slots[0])
        rt_slots = native_runtime._runtime_slots(profile_dir)
        if len(rt_slots) > 1 or any(projects._is_link(slot) for slot in rt_slots):
            raise projects.ProjectError("Legacy runtime folder cannot be linked or duplicated.")
        if rt_slots:
            native_runtime.read(rt_slots[0], verify_source_crc=True)
    return None


def migrate_project(
    projects_root: Path,
    project: Path,
    action: str,
    *,
    profile: str = "",
    replace: bool = False,
    confirm: bool = False,
    name: str = "",
    remove_from_source: bool = False,
) -> dict[str, Any]:
    """Perform a validated migration step on a legacy per-profile C++/DLL project."""
    status = _validate_migration_preconditions(
        projects_root,
        project,
        action,
        profile=profile,
        replace=replace,
        confirm=confirm,
        name=name,
        remove_from_source=remove_from_source,
    )
    checkpoint_id, checkpoint_error = _backup_checkpoint(project)

    steps: list[str] = []
    created_project: dict[str, Any] | None = None
    removed_profile = ""

    if action == "auto_upgrade":
        assert status is not None
        if status["legacy_receipt"]:
            steps.append(_clean_receipt(project))
        if status["profile_cpp"]:
            steps.append(_promote_cpp(project, status["profile_cpp"][0]["key"], replace=False))
        if status["profile_runtimes"]:
            steps.append(_promote_runtime(project, status["profile_runtimes"][0]["key"], replace=False))
        for item in status["stock_overrides"]:
            steps.append(_clear_stock_override(project, item["key"]))
        summary = "Updated project to the AI-level C++/DLL layout."
    elif action == "clean_receipt":
        summary = _clean_receipt(project)
        steps.append(summary)
    elif action == "promote_cpp":
        summary = _promote_cpp(project, profile, replace=replace)
        steps.append(summary)
    elif action == "remove_profile_cpp":
        summary = _remove_profile_cpp(project, profile, confirm=confirm)
        steps.append(summary)
    elif action == "promote_runtime":
        summary = _promote_runtime(project, profile, replace=replace)
        steps.append(summary)
    elif action == "remove_profile_runtime":
        summary = _remove_profile_runtime(project, profile, confirm=confirm)
        steps.append(summary)
    elif action == "clear_stock_override":
        summary = _clear_stock_override(project, profile)
        steps.append(summary)
    else:
        summary, created_project, removed_profile = _split_profile(
            projects_root,
            project,
            profile,
            name=name,
            remove_from_source=remove_from_source,
        )
        steps.append(summary)

    result: dict[str, Any] = {
        "project": project.name,
        "action": action,
        "summary": summary,
        "steps": steps,
        "legacy_native": inspect_project(project),
    }
    if checkpoint_id is not None:
        result["checkpoint"] = checkpoint_id
    if checkpoint_error is not None:
        result["checkpoint_error"] = checkpoint_error
    if created_project is not None:
        result["created_project"] = created_project
    if removed_profile:
        result["removed_profile"] = removed_profile
    return result

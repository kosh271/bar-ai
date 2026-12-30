"""Install an editable project without changing the stock BARbarIAn."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from . import native_runtime
from .native_runtime import Runtime, sha256 as _file_sha256
from .projects import (
    ProjectError, _is_link, _profile_path, list_profiles, profile_files, profile_game_key, project_metadata,
    validate_deploy_metadata, validate_deploy_name,
)


class InstallationError(Exception):
    """An AI could not be installed or removed safely."""


@dataclass(frozen=True)
class InstallResult:
    path: Path
    changed: bool
    entries: tuple[dict, ...] = ()
    removed_versions: tuple[str, ...] = ()


VERSION = "1"
_VERSION = re.compile(r"1(?:-[0-9a-f]{16})?\Z")
OWNER = "BAR AI Editor"
MANIFEST = ".bar-ai-editor.json"
LOBBY_FILE = Path("LuaMenu") / "configs" / "gameConfig" / "byar" / "aiSimpleName.lua"
BEGIN = "-- BEGIN BAR AI EDITOR ENTRIES"
END = "-- END BAR AI EDITOR ENTRIES"
BASE = (
    'local names = VFS.Include("LuaMenu/configs/gameConfig/byar/aiSimpleName.lua", nil, VFS.ZIP)\n'
    "local subnameMap = {}\n"
    "local originalGetAiSimpleName = names.GetAiSimpleName\n"
    "local function GetAiSimpleName(name)\n"
    "    return subnameMap[name] or originalGetAiSimpleName(name)\n"
    "end\n"
    "local simpleAiOrder = names.simpleAiOrder\n"
    "local aiTooltip = names.aiTooltip\n"
    "return { GetAiSimpleName = GetAiSimpleName, simpleAiOrder = simpleAiOrder, aiTooltip = aiTooltip }\n"
)


def _link(path: Path) -> bool:
    return _is_link(path)


def _check_links(root: Path, path: Path) -> None:
    candidate = root
    if _link(candidate):
        raise InstallationError(f"Installation paths cannot contain links: {candidate}")
    for part in path.relative_to(root).parts:
        candidate = candidate / part
        if _link(candidate):
            raise InstallationError(f"Installation paths cannot contain links: {candidate}")


def _lua(value: str) -> str:
    return "'" + "".join(
        "\\%03d" % ord(char) if ord(char) < 32 or ord(char) == 127
        else "\\\\" if char == "\\" else "\\'" if char == "'" else char
        for char in value
    ) + "'"


def _metadata(project: Path) -> tuple[str, str, str]:
    try:
        info = project_metadata(project)
        if project.name != info["short_name"]:
            raise InstallationError("Project folder does not match its short name.")
        profiles = dict(list_profiles(project))
        validate_deploy_metadata(info, set(profiles))
        return info["short_name"], info["name"], info["default_profile"]
    except ProjectError as error:
        raise InstallationError(str(error)) from error


def runtime_for_engine(runtime: Runtime | None, engine: str) -> tuple[str, str] | None:
    if runtime is None:
        return None
    if runtime.engine != engine:
        return ("incompatible_engine", f"This native runtime targets {runtime.engine}, but {engine} is selected.")
    if runtime.dll is None:
        return ("build_required", "Build the native runtime before installing or testing this profile.")
    return None


def runtime_version(runtime: Runtime | None) -> str:
    if runtime is None:
        return VERSION
    if not runtime.dll_sha256:
        raise InstallationError("Build the native runtime before installing or testing this profile.")
    return f"{VERSION}-{runtime.dll_sha256[:16]}"


@dataclass
class _Deployment:
    version: str
    profiles: list[tuple[str, str]]
    runtime: Runtime | None
    native: dict[str, dict]
    name: str
    default: str
    game_keys: dict[str, str] = field(default_factory=dict)

    def game_key(self, key: str) -> str:
        return self.game_keys.get(key, key)

    def game_profiles(self) -> list[tuple[str, str]]:
        return [(self.game_key(key), label) for key, label in self.profiles]

    def entry(self, short_name: str) -> dict:
        return {
            "short_name": short_name, "version": self.version, "name": self.name,
            "profiles": [{"key": key, "name": label} for key, label in self.game_profiles()],
        }


def _deployments(project: Path, name: str, default: str, engine: str) -> tuple[list[_Deployment], list[dict]]:
    game_keys: dict[str, str] = {}
    try:
        runtime = native_runtime.attached(project)
        profiles = list_profiles(project)
        reserved_keys = {key.casefold() for key, _ in profiles}
        for key, _label in profiles:
            profile = _profile_path(project, key)
            game_key = profile_game_key(profile)
            if game_key != key:
                if game_key.casefold() in reserved_keys:
                    raise InstallationError(f"In-game profile key {game_key!r} collides with another profile.")
                reserved_keys.add(game_key.casefold())
            game_keys[key] = game_key
    except ProjectError as error:
        raise InstallationError(str(error)) from error
    blocked = runtime_for_engine(runtime, engine)
    if blocked:
        status, message = blocked
        return [], [{"key": key, "name": label, "status": status, "message": message} for key, label in profiles]
    version = runtime_version(runtime)
    native = {key: runtime.summary() for key, _label in profiles} if runtime is not None else {}
    return [_Deployment(version, profiles, runtime, native, name, default, game_keys)], []


def _hashes(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in root.rglob("*"):
        if _link(path):
            raise InstallationError(f"Symbolic links are not supported: {path}")
        if path.is_file() and path != root / MANIFEST:
            result[path.relative_to(root).as_posix()] = _file_sha256(path)
    return result


def _snapshot(root: Path) -> dict[str, str] | None:
    if not root.exists():
        return None
    if _link(root) or not root.is_dir():
        raise InstallationError(f"The AI installation is not a regular directory: {root}")
    result: dict[str, str] = {}
    for path in root.rglob("*"):
        if _link(path):
            raise InstallationError(f"Symbolic links are not supported: {path}")
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            result[f"directory:{relative}"] = ""
        elif path.is_file():
            result[f"file:{relative}"] = _file_sha256(path)
    return result


def _read_manifest(target: Path) -> dict:
    if _link(target / MANIFEST):
        raise InstallationError(f"Installation metadata cannot be a link: {target}")
    try:
        info = json.loads((target / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise InstallationError(f"Cannot read installation metadata in {target}: {error}") from error
    return info if isinstance(info, dict) else {}


def _is_pinned(target: Path) -> bool:
    return _read_manifest(target).get("pinned") is True


def _write_manifest_atomic(target: Path, manifest: dict) -> None:
    manifest_path = target / MANIFEST
    if _link(target) or _link(manifest_path):
        raise InstallationError(f"Installation metadata cannot be a link: {target}")
    content = json.dumps(manifest, indent=2) + "\n"
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=target, prefix=".manifest-", delete=False
        ) as file:
            temporary = file.name
            file.write(content)
        os.replace(temporary, manifest_path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)


def list_pinned(data: Path, engine: str, short_name: str) -> tuple[str, ...]:
    """Return sorted managed versions currently pinned as champions for short_name."""
    parent, managed = _installed_targets(data, engine, short_name)
    return tuple(sorted(version for version in managed if _is_pinned(parent / version)))


def pin_version(
    data: Path, engine: str, short_name: str, version: str, *, unpin_others: bool = False,
) -> tuple[str, ...]:
    """Pin a managed installed version so future installs preserve it alongside the active version."""
    if not _VERSION.fullmatch(version):
        raise InstallationError("Invalid AI installation version.")
    parent, managed = _installed_targets(data, engine, short_name)
    if version not in managed:
        raise InstallationError(f"Managed AI version {short_name}:{version} is not installed for {engine}.")
    target = parent / version
    if not _unchanged(target):
        raise InstallationError(f"Installed AI files have been modified; cannot pin {short_name}:{version}.")
    manifest = _read_manifest(target)
    if manifest.get("pinned") is not True:
        manifest["pinned"] = True
        _write_manifest_atomic(target, manifest)
    if unpin_others:
        for other in managed:
            if other == version:
                continue
            other_target = parent / other
            other_manifest = _read_manifest(other_target)
            if other_manifest.pop("pinned", None) is not None:
                _write_manifest_atomic(other_target, other_manifest)
    return list_pinned(data, engine, short_name)


def unpin_version(data: Path, engine: str, short_name: str, version: str) -> tuple[str, ...]:
    """Remove the champion pin from a managed installed version."""
    if not _VERSION.fullmatch(version):
        raise InstallationError("Invalid AI installation version.")
    parent, managed = _installed_targets(data, engine, short_name)
    if version not in managed:
        raise InstallationError(f"Managed AI version {short_name}:{version} is not installed for {engine}.")
    target = parent / version
    manifest = _read_manifest(target)
    if manifest.pop("pinned", None) is not None:
        _write_manifest_atomic(target, manifest)
    return list_pinned(data, engine, short_name)


def _managed(target: Path, short_name: str) -> bool:
    info = _read_manifest(target)
    return (info.get("owner") == OWNER and info.get("short_name") == short_name
            and info.get("version", VERSION) == target.name)


def _unchanged(target: Path) -> bool:
    return _read_manifest(target).get("files") == _hashes(target)


def _info(stock: str, short_name: str, display: str, version: str = VERSION) -> str:
    for key, value in (("shortName", short_name), ("version", version), ("name", display)):
        pattern = rf"(\bkey\s*=\s*['\"]{key}['\"]\s*,\s*value\s*=\s*)['\"][^'\"]*['\"]"
        stock, count = re.subn(pattern, lambda match: match.group(1) + _lua(value), stock)
        if count != 1:
            raise InstallationError(f"Stock AIInfo.lua has an unsupported {key} entry.")
    return stock


def _options(stock: str, profiles: list[tuple[str, str]], default: str) -> str:
    pattern = r"(?m)^return\s+options\s*$"
    if len(re.findall(pattern, stock)) != 1:
        raise InstallationError("Stock AIOptions.lua has an unsupported return statement.")
    entries = ",\n".join(
        f"        {{ key = {_lua(key)}, name = {_lua(name)}, desc = {_lua(name)} }}"
        for key, name in profiles
    )
    addition = (
        "local foundProfile = false\n"
        "local foundGameConfig = false\n"
        "for _, option in ipairs(options) do\n"
        "    if option.key == 'profile' then\n"
        "        foundProfile = true\n"
        f"        option.def = {_lua(default)}\n"
        f"        option.items = {{\n{entries}\n        }}\n"
        "    elseif option.key == 'game_config' then\n"
        "        foundGameConfig = true\n"
        "        option.def = false\n"
        "    end\n"
        "end\n"
        "assert(foundProfile and foundGameConfig, 'Missing BARbarIAn options')\n"
        "return options"
    )
    return re.sub(pattern, lambda _match: addition, stock)


def _package_inputs(stock: Path, short_name: str, group: _Deployment) -> tuple[Path, str, str]:
    dll = group.runtime.dll if group.runtime is not None else stock / "SkirmishAI.dll"
    if dll is None or not dll.is_file() or _link(dll):
        raise InstallationError(f"The runtime DLL is missing or is a link: {dll}")
    info, options = stock / "AIInfo.lua", stock / "AIOptions.lua"
    for source in (info, options):
        if not source.is_file() or _link(source):
            raise InstallationError(f"Stock BARbarIAn file not found or is a link: {source}")
    return (dll, _info(info.read_text(encoding="utf-8"), short_name, group.name, group.version),
            _options(options.read_text(encoding="utf-8"), group.game_profiles(), group.game_key(group.default)))


def _profile_destinations(project: Path, group: _Deployment) -> Iterator[tuple[Path, Path]]:
    for key, _name in group.profiles:
        profile = _profile_path(project, key)
        files = profile_files(profile)
        if Path("script") / "init.as" not in files or Path("script") / "main.as" not in files:
            raise InstallationError(f"Profile {key} is missing init.as or main.as.")
        for destination in dict.fromkeys((key, group.game_key(key))):
            for relative in files:
                yield profile / relative, Path(relative.parts[0]) / destination / Path(*relative.parts[1:])


def _expected_hashes(project: Path, stock: Path, short_name: str, group: _Deployment) -> dict[str, str]:
    dll, info_text, options_text = _package_inputs(stock, short_name, group)
    result = {
        "SkirmishAI.dll": _file_sha256(dll),
        "AIInfo.lua": hashlib.sha256(info_text.replace("\n", os.linesep).encode("utf-8")).hexdigest(),
        "AIOptions.lua": hashlib.sha256(options_text.replace("\n", os.linesep).encode("utf-8")).hexdigest(),
    }
    for source, destination in _profile_destinations(project, group):
        result[destination.as_posix()] = _file_sha256(source)
    return result


def inspect_status(project: Path, data: Path, engine: str) -> dict[str, object]:
    """Compare a Studio project against its installation in the selected engine without mutating files."""
    short_name, name, default = _metadata(project)
    groups, pending = _deployments(project, name, default, engine)
    stock, parent, managed = _targets(data, engine, short_name, allow_other=bool(pending or any(g.native for g in groups)))
    fallback = groups[0].version if groups else (managed[0] if managed else VERSION)
    version = next((group.version for group in groups if group.default == default), fallback)
    target = parent / version
    for group in groups:
        _check_links(parent, parent / group.version)
    existing = [parent / group.version for group in groups if (parent / group.version).exists()]
    found_paths = [*existing, *(parent / key for key in managed if parent / key not in existing)]
    pinned = {version for version in managed if _is_pinned(parent / version)}
    result: dict[str, object] = {
        "installed": bool(found_paths), "managed": bool(found_paths) and all(p.name in managed for p in found_paths),
        "target": str(target), "pending_profiles": pending,
        "deployments": [group.entry(short_name) for group in groups],
        "pinned_versions": sorted(pinned),
    }
    if not groups:
        return {**result, "status": pending[0]["status"], "message": pending[0]["message"]}
    if not found_paths:
        return {**result, "status": "not_installed", "message": "Not installed for this engine."}
    lobby = data / LOBBY_FILE
    _check_links(data, lobby)
    for installed in found_paths:
        _snapshot(installed)
        if installed.name not in managed:
            return {**result, "status": "modified_externally",
                    "message": "Unmanaged AI files exist at the target location."}
        if not _unchanged(installed):
            return {**result, "status": "modified_externally",
                    "message": "Installed AI files were modified outside Studio."}
    try:
        old_lobby = _read_lobby(lobby)
        new_lobby = old_lobby
        for group in groups:
            new_lobby = _lobby_content(new_lobby, f"{short_name} {group.version}", group.name)
    except InstallationError as error:
        return {**result, "status": "modified_externally", "message": str(error)}
    try:
        group_versions = {group.version for group in groups}
        current = (
            group_versions <= set(managed)
            and (set(managed) - pinned) <= group_versions
            and old_lobby == new_lobby
            and all(
                _hashes(parent / group.version) == _expected_hashes(project, stock, short_name, group)
                and _read_manifest(parent / group.version).get("native", {}) == group.native
                for group in groups
            )
        )
    except ProjectError as error:
        raise InstallationError(str(error)) from error
    if current:
        return {**result, "status": "up_to_date", "message": "Installed profiles are up to date." if pending
                else "Installed and up to date."}
    return {**result, "status": "out_of_date", "message": "Saved project changes are not yet installed."}


def _prepare(
    project: Path, stock: Path, target: Path, short_name: str, group: _Deployment,
    *, pinned_versions: set[str] | frozenset[str] = frozenset(),
) -> None:
    dll, info_text, options_text = _package_inputs(stock, short_name, group)
    target.mkdir()
    shutil.copy2(dll, target / "SkirmishAI.dll")
    (target / "AIInfo.lua").write_text(info_text, encoding="utf-8")
    (target / "AIOptions.lua").write_text(options_text, encoding="utf-8")
    for source, relative in _profile_destinations(project, group):
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    files = _hashes(target)
    if group.runtime is not None and files["SkirmishAI.dll"] != group.runtime.dll_sha256:
        raise InstallationError("The native DLL changed during installation; retry.")
    manifest: dict = {"owner": OWNER, "short_name": short_name, "files": files}
    if group.native:
        manifest.update(version=group.version, native=group.native)
    if group.version in pinned_versions:
        manifest["pinned"] = True
    (target / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _lobby_entries(text: str) -> tuple[str, dict[str, str]]:
    if text.count(BEGIN) != text.count(END) or text.count(BEGIN) > 1:
        raise InstallationError("The lobby AI-name file has damaged editor markers; no files were changed.")
    if BEGIN not in text:
        if not all(re.search(pattern, text) for pattern in (
            r"\blocal\s+subnameMap\s*=", r"\blocal\s+simpleAiOrder\s*=",
            r"\blocal\s+aiTooltip\s*=", r"(?m)^return\s*\{",
            r"\breturn\s+subnameMap\s*\[\s*name\s*\]",
            r"\bGetAiSimpleName\s*=\s*GetAiSimpleName\b",
        )) or len(re.findall(r"(?m)^return\s*\{", text)) != 1:
            raise InstallationError("The existing lobby AI-name file has an unsupported structure; no files were changed.")
        return text, {}
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END)
    block = text[start:end]
    lines = block.splitlines()
    if len(lines) < 3 or not lines[1].startswith("-- entries: "):
        raise InstallationError("The lobby AI-name editor entries are invalid; no files were changed.")
    try:
        entries = json.loads(lines[1][len("-- entries: "):])
    except json.JSONDecodeError as error:
        raise InstallationError("The lobby AI-name editor entries are invalid; no files were changed.") from error
    if not isinstance(entries, dict) or any(
        not isinstance(key, str) or not isinstance(value, str) for key, value in entries.items()
    ) or block != _lobby_block(entries):
        raise InstallationError("The lobby AI-name editor entries were modified; no files were changed.")
    after = end + (1 if text[end:end + 1] == "\n" else 0)
    return text[:start] + text[after:], entries


def _lobby_block(entries: dict[str, str]) -> str:
    lines = [BEGIN, "-- entries: " + json.dumps(entries, sort_keys=True, ensure_ascii=True)]
    for key, name in sorted(entries.items()):
        lines.extend((
            f"subnameMap[{_lua(key)}] = {_lua(name)}",
            f"simpleAiOrder[{_lua(key)}] = 2",
            f"aiTooltip[{_lua(key)}] = {_lua(name)}",
        ))
    return "\n".join([*lines, END])


def _lobby_content(current: str | None, key: str, name: str | None) -> str | None:
    base, entries = _lobby_entries(BASE if current is None else current)
    if name is None:
        entries.pop(key, None)
    else:
        if key not in entries and re.search(r"\[\s*['\"]" + re.escape(key) + r"['\"]\s*\]", base):
            raise InstallationError(f"The lobby already contains an unmanaged entry for {key}.")
        entries[key] = name
    if not entries:
        return None if base == BASE else base
    match = re.search(r"(?m)^return\s*\{", base)
    if match is None:
        raise InstallationError("The lobby AI-name file has no supported return statement.")
    return base[:match.start()] + _lobby_block(entries) + "\n" + base[match.start():]


def _read_lobby(path: Path) -> str | None:
    if _link(path):
        raise InstallationError(f"The lobby AI-name file is a symbolic link: {path}")
    try:
        with path.open(encoding="utf-8", newline="") as file:
            return file.read()
    except FileNotFoundError:
        return None


def _write_lobby(path: Path, expected: str | None, content: str | None) -> None:
    if _read_lobby(path) != expected:
        raise InstallationError("The shared lobby AI-name file changed during installation; retry.")
    if content is None:
        if expected is not None:
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as file:
            temporary = file.name
            file.write(content)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)


def _targets(data: Path, engine: str, short_name: str, *,
             allow_other: bool = False) -> tuple[Path, Path, tuple[str, ...]]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", engine) or engine in (".", ".."):
        raise InstallationError("Invalid engine folder.")
    engine_dir = data / "engine" / engine
    if not engine_dir.is_dir() or engine_dir.is_symlink():
        raise InstallationError(f"Engine folder not found or is a link: {engine_dir}")
    root = engine_dir / "AI" / "Skirmish"
    stock = root / "BARb" / "stable"
    parent = root / short_name
    _check_links(data, parent)
    _check_links(data, stock)
    managed = []
    if parent.exists():
        if not parent.is_dir():
            raise InstallationError(f"The AI installation parent is not a regular directory: {parent}")
        other = []
        for child in sorted(parent.iterdir()):
            if child.name.startswith(".bar-ai-"):
                raise InstallationError(f"An interrupted installation needs attention: {child}")
            if _VERSION.fullmatch(child.name) and child.is_dir() and not _link(child) and _managed(child, short_name):
                managed.append(child.name)
            elif child.name != VERSION:
                other.append(child)
        if other and not allow_other and not managed:
            raise InstallationError(f"Another version already uses this AI name: {other[0]}")
    return stock, parent, tuple(managed)


def installed_versions(data: Path, engine: str, short_name: str) -> tuple[str, ...]:
    return _installed_targets(data, engine, short_name)[1]


def _installed_targets(data: Path, engine: str, short_name: str) -> tuple[Path, tuple[str, ...]]:
    try:
        validate_deploy_name(short_name)
    except ProjectError as error:
        raise InstallationError(str(error)) from error
    _stock, parent, managed = _targets(data, engine, short_name, allow_other=True)
    return parent, managed


def _other_installation(data: Path, engine: str, short_name: str, version: str) -> bool:
    engines = data / "engine"
    for other in engines.iterdir():
        if other.name == engine or not other.is_dir():
            continue
        target = other / "AI" / "Skirmish" / short_name / version
        if target.exists():
            _check_links(data, target)
            if _managed(target, short_name):
                return True
    return False


def _expected_project_versions(projects_root: Path | None, short_name: str, engine: str) -> set[str]:
    if projects_root is None:
        return set()
    try:
        root_resolved = projects_root.resolve()
        project = projects_root / short_name
        if not project.is_dir() or _link(project):
            return set()
        if project.resolve().parent != root_resolved:
            return set()
        if not (project / "project.json").is_file() or _link(project / "project.json"):
            return set()
        short, name, default = _metadata(project)
        if short != short_name:
            return set()
        groups, _ = _deployments(project, name, default, engine)
        return {group.version for group in groups}
    except (ProjectError, InstallationError, OSError):
        return set()


def describe_managed_versions(
    data: Path, engine: str, projects_root: Path | None = None,
) -> dict[tuple[str, str], dict[str, bool]]:
    """Return managed/pinned/is_current metadata keyed by (short_name, version) for an engine."""
    result: dict[tuple[str, str], dict[str, bool]] = {}
    directory = data / "engine" / engine / "AI" / "Skirmish"
    try:
        _check_links(data, directory)
        if not directory.is_dir():
            return result
        children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
    except (OSError, InstallationError):
        return result
    expected_cache: dict[str, set[str]] = {}
    for parent in children:
        try:
            _check_links(data, parent)
            if not parent.is_dir():
                continue
            validate_deploy_name(parent.name)
            for target in sorted(parent.iterdir()):
                if not _VERSION.fullmatch(target.name):
                    continue
                manifest = target / MANIFEST
                _check_links(data, target)
                if not manifest.exists() and not _link(manifest):
                    continue
                if not _managed(target, parent.name):
                    continue
                if parent.name not in expected_cache:
                    expected_cache[parent.name] = _expected_project_versions(projects_root, parent.name, engine)
                result[(parent.name, target.name)] = {
                    "managed": True,
                    "pinned": _is_pinned(target),
                    "is_current": target.name in expected_cache[parent.name],
                }
        except (OSError, InstallationError, ProjectError):
            continue
    return result


def list_managed(
    data: Path, engines: tuple[str, ...], *, projects_root: Path | None = None,
) -> tuple[list[dict[str, object]], list[str]]:
    """List deployments by their on-disk manifests, including deleted projects."""
    entries = []
    issues = []
    names = {}
    try:
        lobby = data / LOBBY_FILE
        _check_links(data, lobby)
        _base, names = _lobby_entries(_read_lobby(lobby) or BASE)
    except (OSError, InstallationError, UnicodeError) as error:
        issues.append(str(error))
    for engine in engines:
        directory = data / "engine" / engine / "AI" / "Skirmish"
        try:
            _check_links(data, directory)
            if not directory.is_dir():
                continue
            children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        except (OSError, InstallationError) as error:
            issues.append(f"{engine}: {error}")
            continue
        expected_cache: dict[str, set[str]] = {}
        for parent in children:
            try:
                _check_links(data, parent)
                if not parent.is_dir():
                    continue
                for target in sorted(parent.iterdir()):
                    if not _VERSION.fullmatch(target.name):
                        continue
                    manifest = target / MANIFEST
                    _check_links(data, target)
                    if not manifest.exists() and not _link(manifest):
                        continue
                    validate_deploy_name(parent.name)
                    if not _managed(target, parent.name):
                        continue
                    if parent.name not in expected_cache:
                        expected_cache[parent.name] = _expected_project_versions(projects_root, parent.name, engine)
                    entries.append({
                        "project": parent.name,
                        "name": names.get(f"{parent.name} {target.name}", parent.name),
                        "engine": engine,
                        "path": str(target),
                        "version": target.name,
                        "pinned": _is_pinned(target),
                        "is_current": target.name in expected_cache[parent.name],
                    })
            except (OSError, InstallationError, ProjectError) as error:
                issues.append(f"{engine}: {error}")
    return entries, issues


def _apply_versions(parent: Path, originals: dict[str, dict[str, str] | None],
                    lobby: Path, old_lobby: str | None, new_lobby: str | None, *,
                    removing: bool, prepare: Callable[[Path], dict[str, Path]]) -> bool:
    action = "removal" if removing else "installation"
    temp = Path(tempfile.mkdtemp(prefix=".bar-ai-remove-" if removing else ".bar-ai-stage-", dir=parent))
    safe_to_clean = True
    try:
        staged = prepare(temp)
        versions = []
        for version, original in originals.items():
            if _snapshot(parent / version) != original:
                raise InstallationError(f"The installed AI changed during {action}; retry.")
            if version not in staged or _snapshot(staged[version]) != original:
                versions.append(version)
        if not versions and old_lobby == new_lobby:
            return False
        backed_up, published = [], []
        try:
            for version in versions:
                target = parent / version
                if originals[version] is not None:
                    backup = temp / ("previous" if version == VERSION else f"previous-{version}")
                    target.rename(backup)
                    backed_up.append((backup, target))
                if version in staged:
                    staged[version].rename(target)
                    published.append((target, staged[version]))
            _write_lobby(lobby, old_lobby, new_lobby)
        except (OSError, InstallationError) as error:
            try:
                for active, source in reversed(published):
                    active.rename(source)
                for backup, target in reversed(backed_up):
                    backup.rename(target)
            except OSError as rollback_error:
                safe_to_clean = False
                raise InstallationError(
                    f"{action.capitalize()} failed ({error}) and rollback failed ({rollback_error}). "
                    f"Files were retained for recovery in {temp}."
                ) from rollback_error
            raise
        return True
    finally:
        if safe_to_clean:
            shutil.rmtree(temp)


def install(
    project: Path, data: Path, engine: str, confirm: Callable[[str], bool],
    *, keep_versions: tuple[str, ...] | list[str] = (),
) -> InstallResult:
    short_name, name, default = _metadata(project)
    groups, pending = _deployments(project, name, default, engine)
    if not groups:
        raise InstallationError(pending[0]["message"])
    stock, parent, managed = _targets(data, engine, short_name, allow_other=bool(pending or any(g.native for g in groups)))
    target = parent / next((group.version for group in groups if group.default == default), groups[0].version)
    wanted = {group.version: group for group in groups}
    pinned = {version for version in managed if _is_pinned(parent / version)}
    preserved = pinned | (set(keep_versions) & set(managed))
    obsolete = tuple(version for version in managed if version not in wanted and version not in preserved)
    lobby = data / LOBBY_FILE
    _check_links(data, lobby)
    old_lobby = new_lobby = _read_lobby(lobby)
    for group in groups:
        new_lobby = _lobby_content(new_lobby, f"{short_name} {group.version}", group.name)
    for version in obsolete:
        if not _other_installation(data, engine, short_name, version):
            new_lobby = _lobby_content(new_lobby, f"{short_name} {version}", None)
    if old_lobby is not None and BEGIN not in old_lobby and not confirm(
        f"Extend the existing shared lobby AI-name file without replacing its entries?\n\n{lobby}"
    ):
        raise InstallationError("Installation cancelled; no files were changed.")
    originals = {}
    for version in (*wanted, *obsolete):
        path = parent / version
        _check_links(parent, path)
        original = originals[version] = _snapshot(path)
        if original is None or version in managed and _unchanged(path):
            continue
        if version != VERSION and version not in managed:
            raise InstallationError(f"Unmanaged AI files already use native version {version}: {path}")
        if not confirm(
            f"Replace the existing {'modified' if version in managed else 'unmanaged'} AI files?\n\n{path}\n\n"
            "The replaced files will not be restored on removal."
        ):
            raise InstallationError("Installation cancelled; no files were changed.")

    def stage(temp: Path) -> dict[str, Path]:
        staged = {}
        try:
            for group in groups:
                directory = temp / group.version
                _prepare(project, stock, directory, short_name, group, pinned_versions=pinned)
                staged[group.version] = directory
        except ProjectError as error:
            raise InstallationError(str(error)) from error
        return staged

    parent.mkdir(parents=True, exist_ok=True)
    changed = _apply_versions(parent, originals, lobby, old_lobby, new_lobby, removing=False, prepare=stage)
    return InstallResult(target, changed, tuple(group.entry(short_name) for group in groups), obsolete)


def remove(project: Path, data: Path, engine: str, confirm: Callable[[str], bool]) -> Path:
    try:
        short_name = project_metadata(project)["short_name"]
    except ProjectError as error:
        raise InstallationError(str(error)) from error
    if project.name != short_name:
        raise InstallationError("Project folder does not match its short name.")
    return remove_installed(short_name, data, engine, confirm)


def remove_installed(short_name: str, data: Path, engine: str, confirm: Callable[[str], bool], *,
                     version: str | None = None) -> Path:
    if version is not None and not _VERSION.fullmatch(version):
        raise InstallationError("Invalid AI installation version.")
    parent, managed = _installed_targets(data, engine, short_name)
    versions = managed if version is None else tuple(key for key in managed if key == version)
    if not versions:
        raise InstallationError(f"No editor-managed installation found at {parent / (version or VERSION)}.")
    originals = {}
    for key in versions:
        target = parent / key
        originals[key] = _snapshot(target)
        if originals[key] is None:
            raise InstallationError("The installed AI changed during removal; retry.")
        if not _unchanged(target) and not confirm(
            f"Installed AI files have been modified. Remove them anyway?\n\n{target}"
        ):
            raise InstallationError("Removal cancelled; no files were changed.")
    lobby = data / LOBBY_FILE
    _check_links(data, lobby)
    old_lobby = new_lobby = _read_lobby(lobby)
    for key in versions:
        if not _other_installation(data, engine, short_name, key):
            new_lobby = _lobby_content(new_lobby, f"{short_name} {key}", None)
    _apply_versions(parent, originals, lobby, old_lobby, new_lobby, removing=True, prepare=lambda _temp: {})
    return parent / versions[0]

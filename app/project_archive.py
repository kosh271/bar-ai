"""Bounded ZIP exchange for self-contained Studio projects."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import BinaryIO, Callable, Iterable, Iterator

from . import cpp_workspace, native_runtime, project_history, projects, rust_workspace

MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_EXPANDED_BYTES = 768 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = projects.MAX_WORKSPACE_ENTRIES + native_runtime.MAX_SOURCE_ENTRIES


def _workspace_limits() -> Callable[[tuple[str, ...], int, int], None]:
    text_count = text_total = total = 0
    cpp_totals: dict[tuple[str, ...], tuple[int, int]] = {}

    def check(parts: tuple[str, ...], size: int, count: int) -> None:
        nonlocal text_count, text_total, total
        total += size
        if total > MAX_ARCHIVE_EXPANDED_BYTES or count > MAX_ARCHIVE_ENTRIES:
            raise projects.ProjectError("Expanded project archive exceeds its count or size limit.")
        if parts[0] in (cpp_workspace.DIRECTORY, rust_workspace.DIRECTORY):
            owner = parts[:1]
        else:
            owner = ()
        if owner:
            cpp_count, cpp_size = cpp_totals.get(owner, (0, 0))
            cpp_count += 1
            cpp_size += size
            projects.check_workspace_size(size, cpp_size, cpp_count)
            cpp_totals[owner] = (cpp_count, cpp_size)
            return
        text_count += 1
        if len(parts) == 2 and parts[0] == native_runtime.RUNTIME_DIR:
            native_limit = native_runtime.file_limit(parts[-1])
            if native_limit is not None:
                projects.check_workspace_size(0, text_total, text_count)
                if size > native_limit:
                    raise projects.ProjectError("Native runtime archive entry exceeds its size limit.")
                return
        text_total += size
        projects.check_workspace_size(size, text_total, text_count)

    return check


def _validate_native_files(project: Path, profiles: Iterable[str], *, verify_source_crc: bool = False) -> None:
    native_runtime.attached(project, verify_source_crc=verify_source_crc)
    if cpp_workspace.enabled(project) and rust_workspace.enabled(project):
        raise projects.ProjectError("An AI project cannot contain both cpp and rust source folders.")
    if cpp_workspace.enabled(project):
        cpp_workspace.source_files(project / cpp_workspace.DIRECTORY)
    if rust_workspace.enabled(project):
        rust_workspace.source_files(project / rust_workspace.DIRECTORY)
    for key in profiles:
        profile = projects._profile_path(project, key)
        if cpp_workspace.enabled(profile) or rust_workspace.enabled(profile) or native_runtime._runtime_slots(profile):
            raise projects.ProjectError("Native sources and native runtimes belong at the AI project level, not inside profiles.")


def write(project: Path, output: BinaryIO) -> None:
    def walk_error(error: OSError) -> None:
        raise error

    if projects._is_link(project):
        raise projects.ProjectError("Project cannot be a link.")
    _validate_native_files(project, (key for key, _name in projects.list_profiles(project)))
    count = 0
    check = _workspace_limits()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for root, directories, filenames in os.walk(project, onerror=walk_error):
            parent = Path(root)
            ignored = (rust_workspace._IGNORED_DIRECTORIES
                       if parent == project / rust_workspace.DIRECTORY else frozenset())
            directories[:] = sorted(
                name for name in directories
                if not projects.is_private_path_name(name)
                and not projects._is_link(parent / name)
                and name.casefold() not in ignored
            )
            for name in sorted(filenames):
                path = parent / name
                if projects.is_private_path_name(name) or projects._is_link(path):
                    continue
                relative = path.relative_to(project).as_posix()
                parts = projects.workspace_path_parts(relative)
                info = path.stat()
                if not stat.S_ISREG(info.st_mode):
                    raise projects.ProjectError(f"Project contains a non-regular file: {relative}")
                count += 1
                check(parts, info.st_size, count)
                archive.write(path, relative)
    if output.tell() > MAX_ARCHIVE_BYTES:
        raise projects.ProjectError("Compressed project archive exceeds its size limit.")


def _checked_members(
    archive: zipfile.ZipFile, check: Callable[[tuple[str, ...], int, int], None],
) -> Iterator[tuple[zipfile.ZipInfo, tuple[str, ...]]]:
    entries = archive.infolist()
    paths: dict[tuple[str, ...], tuple[tuple[str, ...], bool]] = {}
    seen: set[tuple[str, ...]] = set()
    for entry in entries:
        parts = projects.workspace_path_parts(entry.orig_filename)
        if entry.orig_filename != entry.filename:
            raise projects.ProjectError("Invalid ZIP filename.")
        if parts in seen:
            raise projects.ProjectError(f"Duplicate ZIP path: {entry.filename!r}")
        seen.add(parts)
        directory = entry.is_dir()
        mode = stat.S_IFMT(entry.external_attr >> 16)
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise projects.ProjectError(f"Unsupported ZIP compression for entry: {entry.filename!r}")
        if (mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or entry.external_attr & 0x400 or entry.flag_bits & 1
                or (directory and entry.file_size)):
            raise projects.ProjectError(f"Unsupported ZIP entry: {entry.filename!r}")
        check(parts, entry.file_size, len(entries))
        for length in range(1, len(parts) + 1):
            prefix = parts[:length]
            key = tuple(part.casefold() for part in prefix)
            value = (prefix, directory or length < len(parts))
            previous = paths.setdefault(key, value)
            if previous != value:
                raise projects.ProjectError(f"Conflicting ZIP path: {entry.filename!r}")
        yield entry, parts


def _extract_members(
    archive: zipfile.ZipFile, staged: Path, members: Iterable[tuple[zipfile.ZipInfo, tuple[str, ...]]],
) -> None:
    for entry, parts in members:
        target = staged.joinpath(*parts)
        if entry.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            output = target.open("xb")
        except FileExistsError as error:
            raise projects.ProjectError(f"Duplicate ZIP path: {entry.filename!r}") from error
        with output, archive.open(entry) as source:
            shutil.copyfileobj(source, output, length=64 * 1024)
            if output.tell() != entry.file_size:
                raise projects.ProjectError(f"Incomplete ZIP entry: {entry.filename!r}")


def _extract(archive: zipfile.ZipFile, staged: Path) -> None:
    _extract_members(archive, staged, _checked_members(archive, _workspace_limits()))


def load(root: Path, source: BinaryIO) -> Path:
    if source.seek(0, os.SEEK_END) > MAX_ARCHIVE_BYTES:
        raise projects.ProjectError("Compressed project archive exceeds its size limit.")
    if projects._is_link(root):
        raise projects.ProjectError("Projects directory cannot be a link.")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=root) as temporary:
        staged = Path(temporary) / "project"
        staged.mkdir()
        try:
            with zipfile.ZipFile(source) as archive:
                _extract(archive, staged)
        except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as error:
            raise projects.ProjectError(f"Invalid project ZIP: {error}") from error
        metadata = projects.project_metadata(staged)
        key = metadata["short_name"]
        profiles = dict(projects.list_profiles(staged))
        projects.validate_deploy_metadata(metadata, set(profiles))
        _validate_native_files(staged, profiles, verify_source_crc=True)
        for profile_key in profiles:
            profile = projects._profile_path(staged, profile_key)
            files = {path.as_posix(): path for path in projects.profile_files(profile)}
            if not {"script/init.as", "script/main.as"}.issubset(files) or not any(
                path.startswith("config/") for path in files
            ):
                raise projects.ProjectError(f"Incomplete profile in project ZIP: {profile_key}")
            for relative in files.values():
                try:
                    (profile / relative).read_text(encoding="utf-8")
                except UnicodeError as error:
                    raise projects.ProjectError(f"Profile file must be UTF-8: {relative}") from error
        target = projects._unique_child(root, key)
        projects.rename_directory(staged, target)
    try:
        project_history.ensure(target)
    except Exception:
        try:
            projects._delete_tree(target)
        except (OSError, projects.ProjectError):
            pass
        raise
    return target

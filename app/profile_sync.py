"""Safely sync a config or script file across sibling profiles while preserving identity keys."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile

from . import profile_text, projects


def _validate_relative_path(relative_path: str) -> PurePosixPath:
    if not isinstance(relative_path, str) or not relative_path or "\x00" in relative_path or "\\" in relative_path:
        raise projects.ProjectError("Relative file path must use forward slashes and be non-empty.")
    rel = PurePosixPath(relative_path)
    if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
        raise projects.ProjectError(f"Invalid relative profile file path: {relative_path!r}")
    for part in rel.parts:
        if part.casefold() in {".git"} or part.startswith(".staging-") or part.endswith(".tmp"):
            raise projects.ProjectError(f"Refusing to sync private or staging path: {relative_path!r}")
        if part.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *{f"COM{i}" for i in range(1, 10)}, *{f"LPT{i}" for i in range(1, 10)}}:
            raise projects.ProjectError(f"Reserved Windows device name in path: {relative_path!r}")
    return rel


def _check_regular_file(root: Path, rel: PurePosixPath) -> Path:
    if projects._is_link(root) or not root.is_dir():
        raise projects.ProjectError(f"Profile directory is missing or is a link: {root}")
    cur = root
    for part in rel.parts:
        cur = cur / part
        if projects._is_link(cur):
            raise projects.ProjectError(f"Profile path cannot contain links: {cur}")
    if not cur.is_file():
        raise projects.ProjectError(f"Profile file not found: {cur}")
    return cur


def _string_key_pattern(key: str) -> re.Pattern[str]:
    return re.compile(rf'("{re.escape(key)}"\s*:\s*")((?:\\.|[^"\\])*)(")')


def _splice_preserved_keys(source_text: str, target_text: str, preserve_keys: tuple[str, ...]) -> str:
    updated = source_text
    for key in preserve_keys:
        if not key or not isinstance(key, str):
            continue
        pattern = _string_key_pattern(key)
        target_match = pattern.search(target_text)
        if target_match is None:
            continue
        target_val = target_match.group(2)
        updated, _count = pattern.subn(
            lambda m: m.group(1) + target_val + m.group(3),
            updated,
            count=1,
        )
    return updated


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.sync-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, stat.S_IMODE(mode))
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def sync_profile_file(
    project: Path,
    source_profile: str,
    relative_path: str = "config/ai.json",
    *,
    preserve_keys: tuple[str, ...] = ("profile_name",),
) -> dict:
    """Copy a file from source_profile to all sibling profiles, preserving selected JSON string keys."""
    if projects._is_link(project) or not project.is_dir():
        raise projects.ProjectError(f"Project directory is missing or is a link: {project}")
    rel = _validate_relative_path(relative_path)
    source_dir = projects._profile_path(project, source_profile)
    source_file = _check_regular_file(source_dir, rel)
    source_bytes = profile_text.read(source_file)
    try:
        source_text = source_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise projects.ProjectError(f"Source profile file must be UTF-8: {relative_path}") from error

    updated: list[str] = []
    unchanged: list[str] = []
    skipped: list[str] = []

    for key, _label in projects.list_profiles(project):
        if key == source_profile:
            continue
        target_dir = projects._profile_path(project, key)
        candidate = target_dir.joinpath(*rel.parts)
        cur = target_dir
        linked = projects._is_link(cur)
        for part in rel.parts:
            cur = cur / part
            if projects._is_link(cur):
                linked = True
                break
        if linked:
            raise projects.ProjectError(f"Refusing to follow link in sibling profile {key}: {relative_path}")
        if not candidate.is_file():
            skipped.append(key)
            continue
        target_bytes = profile_text.read(candidate)
        try:
            target_text = target_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise projects.ProjectError(f"Sibling profile file must be UTF-8 ({key}/{relative_path}).") from error

        new_text = _splice_preserved_keys(source_text, target_text, preserve_keys)
        new_bytes = new_text.encode("utf-8")
        if new_bytes == target_bytes:
            unchanged.append(key)
            continue
        mode = candidate.stat().st_mode
        _write_atomic(candidate, new_bytes, mode)
        updated.append(key)

    return {
        "project": project.name,
        "source_profile": source_profile,
        "path": rel.as_posix(),
        "preserve_keys": list(preserve_keys),
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
    }

"""Validated native AI attachments and their portable source archives."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import struct
import tempfile
import urllib.parse
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import projects

RUNTIME_DIR = "runtime"
MANIFEST = "runtime.json"
DLL = "SkirmishAI.dll"
SOURCE = "source.zip"
RECOIL_WINDOWS_X64 = "recoil-windows-x64"
CPP_SOURCE_KIND = "studio-cpp"
MAX_DLL_BYTES = 128 * 1024 * 1024
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024
MAX_SOURCE_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_SOURCE_FILE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_ENTRIES = 20000

_FIELDS = frozenset({"engine", "recipe", "source_url", "source_revision", "dll_sha256", "source_sha256", "build"})
_BUILD_FIELDS = frozenset({"recipe", "engine", "engine_revision", "compiler_image", "build_type",
                           "source_sha256", "dll_sha256"})
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_ENGINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


@dataclass(frozen=True)
class Runtime:
    path: Path
    engine: str
    recipe: str
    source_url: str
    source_revision: str
    dll_sha256: str
    source_sha256: str
    build: dict[str, str] | None

    @property
    def dll(self) -> Path | None:
        return self.path / DLL if self.dll_sha256 else None

    @property
    def source(self) -> Path | None:
        return self.path / SOURCE if self.source_sha256 else None

    @property
    def from_cpp(self) -> bool:
        return self.build is not None and self.build.get("source_kind") == CPP_SOURCE_KIND

    def metadata(self) -> dict:
        return {key: getattr(self, key) for key in sorted(_FIELDS)}

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.metadata(), sort_keys=True).encode("ascii")).hexdigest()

    def summary(self) -> dict:
        return {**self.metadata(), "fingerprint": self.fingerprint, "state": "ready" if self.dll else "source_only"}

    def files(self) -> tuple[Path, ...]:
        return (self.path / MANIFEST, *(path for path in (self.dll, self.source) if path is not None))


def file_limit(name: str) -> int | None:
    return {MANIFEST: MAX_MANIFEST_BYTES, DLL: MAX_DLL_BYTES, SOURCE: MAX_SOURCE_BYTES}.get(name)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _regular(path: Path, maximum: int) -> int:
    if projects._is_link(path) or not path.is_file():
        raise projects.ProjectError(f"Native runtime file is missing or is not a regular file: {path.name}")
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= maximum:
        raise projects.ProjectError(f"Native runtime file is empty or exceeds its size limit: {path.name}")
    return metadata.st_size


def _copy_file(source: Path, destination: Path, maximum: int) -> None:
    remaining = _regular(source, maximum)
    with source.open("rb") as reader, destination.open("xb") as output:
        while remaining:
            chunk = reader.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            output.write(chunk)
            remaining -= len(chunk)
        if remaining or reader.read(1):
            raise projects.ProjectError(f"Native runtime file changed while it was copied: {source.name}")


def validate_dll(path: Path) -> None:
    """Check PE structure and the x64 DLL header without loading the file."""
    size = _regular(path, MAX_DLL_BYTES)
    message = "The native DLL must be a Windows x64 PE DLL."
    with path.open("rb") as stream:
        dos = stream.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            raise projects.ProjectError(message)
        offset = struct.unpack_from("<I", dos, 60)[0]
        if not 64 <= offset <= size - 24:
            raise projects.ProjectError(message)
        stream.seek(offset)
        header = stream.read(24)
        if len(header) != 24:
            raise projects.ProjectError(message)
        signature, machine, sections, _, _, _, optional, flags = struct.unpack("<4sHHIIIHH", header)
        if (signature != b"PE\0\0" or machine != 0x8664 or not flags & 0x2000 or not 1 <= sections <= 96
                or optional < 112 or offset + 24 + optional + sections * 40 > size or stream.read(2) != b"\x0b\x02"):
            raise projects.ProjectError(message)


def _source_entries(archive: zipfile.ZipFile):
    from . import project_archive

    total = 0

    def check(_parts: tuple[str, ...], size: int, count: int) -> None:
        nonlocal total
        total += size
        if size > MAX_SOURCE_FILE_BYTES or total > MAX_SOURCE_EXPANDED_BYTES or count > MAX_SOURCE_ENTRIES:
            raise projects.ProjectError("Native source ZIP exceeds its file count or size limit.")

    return project_archive._checked_members(archive, check)


def _source_zip(path: Path, destination: Path | None = None, *, verify_crc: bool = False) -> None:
    from . import project_archive

    _regular(path, MAX_SOURCE_BYTES)
    try:
        with zipfile.ZipFile(path) as archive:
            members = list(_source_entries(archive))
            if not any(not entry.is_dir() for entry, _parts in members):
                raise projects.ProjectError("The native source ZIP contains no files.")
            if destination is not None:
                project_archive._extract_members(archive, destination, members)
            elif verify_crc:
                invalid = archive.testzip()
                if invalid is not None:
                    raise projects.ProjectError(f"Native source ZIP failed its CRC check: {invalid}")
    except (OSError, zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as error:
        raise projects.ProjectError(f"Invalid native source ZIP: {error}") from error


def extract_source(source: Path, destination: Path) -> None:
    if projects._is_link(destination) or (destination.exists() and (
            not destination.is_dir() or any(destination.iterdir()))):
        raise projects.ProjectError("Native source extraction needs an empty folder.")
    destination.mkdir(parents=True, exist_ok=True)
    _source_zip(source, destination)


def _manifest_value(data: object, directory: Path) -> Runtime:
    if not isinstance(data, dict) or not data.keys() <= _FIELDS:
        raise projects.ProjectError("Invalid native runtime manifest fields.")
    engine = data.get("engine")
    if not isinstance(engine, str) or not _ENGINE.fullmatch(engine) or engine.endswith("."):
        raise projects.ProjectError("Enter a valid Recoil engine folder for the native runtime.")
    try:
        projects.workspace_path_parts(engine)
    except projects.ProjectError as error:
        raise projects.ProjectError("Enter a valid Recoil engine folder for the native runtime.") from error
    fields = {name: data.get(name, "") for name in _FIELDS - {"engine", "build"}}
    for field, value in fields.items():
        if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value):
            raise projects.ProjectError(f"Invalid native runtime {field}.")
    if fields["recipe"] not in ("", RECOIL_WINDOWS_X64):
        raise projects.ProjectError("The native runtime specifies an unsupported build recipe.")
    if fields["source_url"]:
        try:
            url = urllib.parse.urlsplit(fields["source_url"])
            valid = url.scheme in ("http", "https") and url.hostname and url.username is None
        except ValueError:
            valid = False
        if not valid:
            raise projects.ProjectError("Native source provenance must use an HTTP or HTTPS URL.")
    for field in ("dll_sha256", "source_sha256"):
        if fields[field] and not _DIGEST.fullmatch(fields[field]):
            raise projects.ProjectError(f"Invalid native runtime SHA-256 in {field}.")
    if not fields["dll_sha256"] and not fields["source_sha256"]:
        raise projects.ProjectError("A native runtime requires a DLL or a source ZIP.")
    build = data.get("build")
    if build is not None:
        if (not isinstance(build, dict)
                or not _BUILD_FIELDS <= build.keys() <= _BUILD_FIELDS | {"source_kind", "source_profile"}
                or build.get("source_kind", CPP_SOURCE_KIND) != CPP_SOURCE_KIND
                or ("source_kind" in build and (not fields["dll_sha256"] or not fields["source_sha256"]))
                or any(not isinstance(value, str) or not value or len(value) > 2048
                       or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value) for value in build.values())
                or build["engine"] != engine
                or any(build[field] != fields[field] for field in ("recipe", "source_sha256", "dll_sha256"))):
            raise projects.ProjectError("Native build receipt does not match its runtime.")
        if "source_profile" in build and ("source_kind" not in build or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", build["source_profile"])):
            raise projects.ProjectError("Invalid source profile in the native build receipt.")
    return Runtime(path=directory, engine=engine, build=build, **fields)


def read(directory: Path, *, verify_source_crc: bool = False) -> Runtime:
    if projects._is_link(directory) or not directory.is_dir():
        raise projects.ProjectError("Native runtime must be a regular folder.")
    manifest = directory / MANIFEST
    _regular(manifest, MAX_MANIFEST_BYTES)
    try:
        runtime = _manifest_value(json.loads(manifest.read_text(encoding="utf-8")), directory)
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        raise projects.ProjectError(f"Cannot read native runtime manifest: {error}") from error
    if {path.name for path in directory.iterdir()} != {path.name for path in runtime.files()}:
        raise projects.ProjectError("Native runtime contents do not match its manifest.")
    if runtime.dll is not None:
        validate_dll(runtime.dll)
        if sha256(runtime.dll) != runtime.dll_sha256:
            raise projects.ProjectError(f"Native runtime SHA-256 does not match: {DLL}")
    if runtime.source is not None:
        _source_zip(runtime.source, verify_crc=verify_source_crc)
        if sha256(runtime.source) != runtime.source_sha256:
            raise projects.ProjectError(f"Native runtime SHA-256 does not match: {SOURCE}")
    return runtime


def create_bundle(
    directory: Path, *, engine: str, recipe: str = "", dll: Path | None = None, source: Path | None = None,
    source_url: str = "", source_revision: str = "", build: dict[str, str] | None = None,
) -> Runtime:
    if projects._is_link(directory) or (directory.exists() and (
            not directory.is_dir() or any(directory.iterdir()))):
        raise projects.ProjectError("Native runtime creation needs an empty folder.")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=directory.parent) as temporary:
        stage = Path(temporary) / RUNTIME_DIR
        stage.mkdir()
        for path, name, maximum in ((dll, DLL, MAX_DLL_BYTES), (source, SOURCE, MAX_SOURCE_BYTES)):
            if path is not None:
                _copy_file(path, stage / name, maximum)
        data = {
            "engine": engine, "recipe": recipe, "source_url": source_url, "source_revision": source_revision,
            "dll_sha256": sha256(stage / DLL) if dll else "", "source_sha256": sha256(stage / SOURCE) if source else "",
            "build": build,
        }
        _manifest_value(data, stage)
        (stage / MANIFEST).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        read(stage, verify_source_crc=True)
        if directory.exists():
            directory.rmdir()
        stage.rename(directory)
    return read(directory)


def _runtime_slots(owner: Path) -> list[Path]:
    if projects._is_link(owner) or not owner.is_dir():
        raise projects.ProjectError("Native runtime owner must be a regular workspace folder.")
    return [child for child in owner.iterdir() if child.name.casefold() == RUNTIME_DIR]


def _read_attachment(slots: list[Path], *, verify_source_crc: bool = False) -> Runtime | None:
    claimed = any(
        not projects._is_link(slot) and slot.is_dir()
        and any(item.name.casefold() == MANIFEST for item in slot.iterdir())
        for slot in slots
    )
    if not claimed:
        return None
    if len(slots) != 1 or slots[0].name != RUNTIME_DIR:
        raise projects.ProjectError("The native runtime folder must be named runtime.")
    return read(slots[0], verify_source_crc=verify_source_crc)


def attached(owner: Path, *, verify_source_crc: bool = False) -> Runtime | None:
    return _read_attachment(_runtime_slots(owner), verify_source_crc=verify_source_crc)


def _profile_metadata(profile: Path) -> dict[str, str]:
    metadata = profile / "profile.json"
    if projects._is_link(metadata):
        raise projects.ProjectError("Profile metadata cannot be a link.")
    return projects._read_metadata(metadata, ("name",))


def profile_attachment(profile: Path, *, verify_source_crc: bool = False) -> tuple[Runtime | None, bool]:
    direct = attached(profile, verify_source_crc=verify_source_crc)
    if direct and direct.from_cpp:
        raise projects.ProjectError("A generated C++ runtime belongs in an AI project, outside its profiles.")
    stock = _profile_metadata(profile).get("native") == "stock"
    if direct and stock:
        raise projects.ProjectError("A stock profile cannot also have a native runtime attachment.")
    return direct, stock


def effective(project: Path, profile: Path | None = None) -> Runtime | None:
    if profile is None:
        return attached(project)
    return for_profile(profile, lambda: attached(project), generated=claims_generated_runtime(project))


def claims_generated_runtime(project: Path) -> bool:
    """Treat a generated DLL as authoritative even if its payload has become unreadable."""
    directory = project / RUNTIME_DIR
    if projects._is_link(project) or projects._is_link(directory):
        return False
    manifest = directory / MANIFEST
    try:
        _regular(manifest, MAX_MANIFEST_BYTES)
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, projects.ProjectError):
        return False
    build = data.get("build") if isinstance(data, dict) else None
    return isinstance(build, dict) and build.get("source_kind") == CPP_SOURCE_KIND


def for_profile(profile: Path, default: Callable[[], Runtime | None], *, generated: bool) -> Runtime | None:
    if generated:
        return default()
    direct, stock = profile_attachment(profile)
    return direct if direct or stock else default()


def set_runtime(project: Path, profile: Path | None, bundle: Path | None, *, stock: bool = False) -> None:
    if stock and (profile is None or bundle is not None):
        raise projects.ProjectError("The stock override applies to a profile without a custom attachment.")
    owner = project if profile is None else profile
    if profile is not None and (
            profile != project / "profiles" / profile.name or projects._is_link(profile.parent)):
        raise projects.ProjectError("Native runtime profile does not belong to this project.")
    if projects._is_link(project):
        raise projects.ProjectError("Native runtime owner must be a regular workspace folder.")
    destination = owner / RUNTIME_DIR
    slots = _runtime_slots(owner)
    previous = _read_attachment(slots)
    if bundle is not None and not previous and slots:
        raise projects.ProjectError("A runtime path already exists. Move it before attaching a native runtime.")
    metadata = _profile_metadata(profile) if profile is not None else {}
    updated = dict(metadata)
    if stock:
        updated["native"] = "stock"
    else:
        updated.pop("native", None)
    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=owner))
    saved = stage / "previous"
    staged = stage / RUNTIME_DIR
    moved = False
    committed = False
    retain_for_recovery = False
    try:
        if bundle is not None:
            incoming = read(bundle)
            if profile is not None and incoming.from_cpp:
                raise projects.ProjectError("A generated C++ runtime belongs in an AI project, outside its profiles.")
            copy_bundle(incoming, staged)
        slots = _runtime_slots(owner)
        if (_read_attachment(slots) != previous or (bundle is not None and not previous and slots)
                or (profile is not None and _profile_metadata(profile) != metadata)):
            raise projects.ProjectError("The native runtime changed before it could be replaced.")
        if previous:
            destination.rename(saved)
        try:
            if previous and read(saved).fingerprint != previous.fingerprint:
                raise projects.ProjectError("The native runtime changed before it could be replaced.")
            if bundle is not None:
                staged.rename(destination)
                moved = True
            if profile is not None and metadata != updated:
                projects._replace_metadata(profile / "profile.json", updated)
            committed = True
        except (OSError, projects.ProjectError) as error:
            try:
                if moved:
                    destination.rename(staged)
                if saved.exists():
                    saved.rename(destination)
            except OSError as rollback:
                retain_for_recovery = True
                raise projects.ProjectError(
                    f"Could not restore the native runtime after an error. Recovery files are in {stage}: {rollback}",
                ) from error
            raise
    finally:
        if not retain_for_recovery:
            try:
                projects._delete_tree(stage)
            except OSError as error:
                if not committed:
                    raise
                logging.getLogger(__name__).warning("The runtime was updated, but Studio could not clear %s: %s",
                                                   stage, error)


def copy_bundle(runtime: Runtime, destination: Path) -> None:
    if projects._is_link(runtime.path):
        raise projects.ProjectError("Native runtime must be a regular folder.")
    destination.mkdir()
    for item in runtime.files():
        _copy_file(item, destination / item.name, file_limit(item.name))
    if read(destination).fingerprint != runtime.fingerprint:
        raise projects.ProjectError("Native runtime changed while it was being copied.")

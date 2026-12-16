"""Editable native C++ sources owned by a Studio AI project."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile
import time
import zipfile
import zlib

from . import native_runtime, projects


DIRECTORY = "cpp"
TEMPLATE = Path(__file__).with_name("templates") / "barbarian-cpp.zip"
TEMPLATE_URL = "https://github.com/rlcevg/CircuitAI"
# The BARb submodule of the Recoil release pinned by native_build.
TEMPLATE_REVISION = "f4a6ca3ae096631894e194cfa9b4e8e53f4fb78c"
SCRATCH_TEMPLATE = Path(__file__).with_name("templates") / "scratch-cpp"
SCRATCH_SOURCE_LABEL = "From-scratch C++ template"
SCRATCH_TEMPLATE_REVISION = "studio-scratch-cpp"
TEMPLATES = ("barbarian", "scratch")
_SOURCE_EXTENSIONS = frozenset({
    ".asm", ".c", ".cc", ".cmake", ".cpp", ".cxx", ".def", ".h", ".hh", ".hpp", ".hxx", ".in",
    ".inc", ".ipp", ".json", ".lua", ".md", ".rc", ".s", ".tpp", ".txt",
})
_BUILD_DIRECTORIES = {"build", "dist", "cmakefiles", "__pycache__"}
_BUILD_FILES = {"cmakecache.txt", "cmake_install.cmake", "compile_commands.json", "install_manifest.txt"}


def enabled(project: Path) -> bool:
    return os.path.lexists(project / DIRECTORY)


def _rename_directory(source: Path, destination: Path) -> None:
    """Retry transient Windows directory-rename locks after bulk file extraction."""
    for attempt in range(20):
        try:
            source.rename(destination)
            return
        except PermissionError as error:
            if os.name != "nt" or getattr(error, "winerror", None) not in (5, 32) or attempt == 19:
                raise
            time.sleep(min(0.25, 0.05 * (attempt + 1)))


def enable(project: Path, *, template: str = "barbarian") -> None:
    from . import rust_workspace

    if rust_workspace.enabled(project):
        raise projects.ProjectError("This AI project already uses a Rust source workspace.")
    if template not in TEMPLATES:
        raise projects.ProjectError(f"Unsupported C++ template: {template}")
    destination = projects._unique_child(project, DIRECTORY)
    if template == "barbarian" and not TEMPLATE.is_file():
        raise projects.ProjectError("Studio's BARbarIAn C++ template is missing.")
    if template == "scratch" and not SCRATCH_TEMPLATE.is_dir():
        raise projects.ProjectError("Studio's from-scratch C++ template is missing.")
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=project) as temporary:
        source = Path(temporary) / DIRECTORY
        if template == "barbarian":
            native_runtime.extract_source(TEMPLATE, source)
        else:
            files = source_files(SCRATCH_TEMPLATE)
            for relative, item in files.items():
                target = source / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_read(item))
        source_files(source)
        projects._unique_child(project, DIRECTORY)
        _rename_directory(source, destination)


def source_provenance(project: Path) -> tuple[str, str]:
    if not (project / DIRECTORY / "src" / "circuit").is_dir():
        return "", SCRATCH_TEMPLATE_REVISION
    return TEMPLATE_URL, TEMPLATE_REVISION


def source_files(root: Path) -> dict[str, Path]:
    return _inventory(root)[0]


def _file_size(
    path: Path,
    relative: str,
    *,
    label: str = "C++",
    directory_name: str = DIRECTORY,
    extensions: frozenset[str] = _SOURCE_EXTENSIONS,
    build_files: set[str] = _BUILD_FILES,
) -> int:
    name = path.name
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise projects.ProjectError(f"{label} sources must be regular files: {relative}")
    if (name.casefold() in build_files or
            (path.suffix.lower() not in extensions and name not in {"LICENSE", "VERSION"})):
        raise projects.ProjectError(f"Move this non-source file outside {directory_name}: {relative}")
    return info.st_size


def _inventory_tree(
    root: Path,
    *,
    label: str = "C++",
    directory_name: str = DIRECTORY,
    extensions: frozenset[str] = _SOURCE_EXTENSIONS,
    build_directories: set[str] = _BUILD_DIRECTORIES,
    ignored_directories: frozenset[str] = frozenset(),
    build_files: set[str] = _BUILD_FILES,
    missing_message: str = f"Enable C++ to create a regular AI project {DIRECTORY} folder.",
    validate_layout=None,
) -> tuple[dict[str, Path], int]:
    if projects._is_link(root) or not root.is_dir():
        raise projects.ProjectError(missing_message)
    files = {}
    seen = set()
    total = 0

    def walk_error(error: OSError) -> None:
        raise error

    for directory, dirs, names in os.walk(root, onerror=walk_error):
        for name in sorted(dirs):
            path = Path(directory) / name
            if projects._is_link(path):
                relative = path.relative_to(root).as_posix()
                raise projects.ProjectError(f"{label} sources cannot contain links or case collisions: {relative}")
        if ignored_directories:
            dirs[:] = [name for name in dirs if name.casefold() not in ignored_directories]
        for name in sorted(dirs + names):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            parts = projects.workspace_path_parts(relative)
            if relative.casefold() in seen or projects._is_link(path):
                raise projects.ProjectError(f"{label} sources cannot contain links or case collisions: {relative}")
            seen.add(relative.casefold())
            if name in dirs:
                if any(part.casefold() in build_directories or part.startswith(".") for part in parts):
                    raise projects.ProjectError(
                        f"Move the build or hidden directory outside {directory_name}: {relative}"
                    )
                projects.check_workspace_size(0, total, len(seen))
                continue
            size = _file_size(
                path, relative, label=label, directory_name=directory_name,
                extensions=extensions, build_files=build_files,
            )
            total += size
            projects.check_workspace_size(size, total, len(seen))
            files[relative] = path
    if validate_layout is not None:
        validate_layout(files)
    return dict(sorted(files.items())), total


def _validate_cpp_layout(files: dict[str, Path]) -> None:
    if ("CMakeLists.txt" not in files or not any(key.startswith("data/") for key in files)
            or not any(key.startswith("src/") and path.suffix.lower() in {".cc", ".cpp", ".cxx"}
                       for key, path in files.items())):
        raise projects.ProjectError("The cpp folder needs CMakeLists.txt, C++ sources in src/, and data/ build metadata.")


def _inventory(root: Path) -> tuple[dict[str, Path], int]:
    return _inventory_tree(root, validate_layout=_validate_cpp_layout)


def _read(path: Path) -> bytes:
    with path.open("rb") as source:
        data = source.read(projects.MAX_WORKSPACE_FILE_BYTES + 1)
    projects.check_workspace_size(len(data), len(data), 1)
    return data


def capture_files(files: dict[str, Path]) -> dict[str, bytes]:
    contents = {}
    total = 0
    for relative, path in files.items():
        data = _read(path)
        total += len(data)
        projects.check_workspace_size(len(data), total, len(files))
        contents[relative] = data
    return contents


def capture(project: Path) -> dict[str, bytes]:
    return capture_files(source_files(project / DIRECTORY))


def write_snapshot(contents: dict[str, bytes], archive: Path) -> None:
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as output:
        for relative, data in contents.items():
            # ZIP member dates default to the fixed ZIP epoch, independent of checkout times.
            output.writestr(zipfile.ZipInfo(relative), data, compress_type=zipfile.ZIP_DEFLATED)


def matches_files_archive(current: dict[str, Path], archive: Path) -> bool:
    """Return whether a source file mapping matches a built runtime's source ZIP byte-for-byte."""
    try:
        with zipfile.ZipFile(archive) as source:
            entries = {info.filename: info for info in source.infolist() if not info.is_dir()}
            if entries.keys() != current.keys():
                return False
            for relative, path in current.items():
                info = entries[relative]
                data = _read(path)
                if len(data) != info.file_size or (zlib.crc32(data) & 0xFFFFFFFF) != info.CRC:
                    return False
                if source.read(info) != data:
                    return False
    except (OSError, zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, projects.ProjectError):
        return False
    return True


def matches_source_archive(project: Path, archive: Path, *, files: dict[str, Path] | None = None) -> bool:
    """Return whether an AI project's C++ files match a built runtime's source ZIP byte-for-byte."""
    current = source_files(project / DIRECTORY) if files is None else files
    return matches_files_archive(current, archive)


def _source_path(
    project: Path,
    relative: str,
    *,
    label: str = "C++",
    directory_name: str = DIRECTORY,
    extensions: frozenset[str] = _SOURCE_EXTENSIONS,
    build_directories: set[str] = _BUILD_DIRECTORIES,
    build_files: set[str] = _BUILD_FILES,
) -> Path:
    parts = projects.workspace_path_parts(relative)
    root = project / directory_name
    path = root.joinpath(*parts)
    if (relative != "/".join(parts) or not path.is_file()
            or any(projects._is_link(root.joinpath(*parts[:length])) for length in range(len(parts) + 1))
            or any(dir_.casefold() in build_directories or dir_.startswith(".") for dir_ in parts[:-1])):
        raise projects.ProjectError(f"Choose an existing source file in the selected AI's {directory_name} folder.")
    _file_size(
        path, relative, label=label, directory_name=directory_name,
        extensions=extensions, build_files=build_files,
    )
    return path


def _decode(data: bytes) -> tuple[str, str]:
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def read_file(project: Path, relative: str) -> dict[str, str]:
    data = _read(_source_path(project, relative))
    text, encoding = _decode(data)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest(), "text": text, "encoding": encoding}


def save_tree_file(project: Path, path: Path, files: dict[str, Path], total: int,
                   relative: str, sha256: str, text: str) -> dict[str, str]:
    original = _read(path)
    stale = "The source file changed. Read it again before saving."
    if hashlib.sha256(original).hexdigest() != sha256:
        raise projects.ProjectError(stale)
    _, encoding = _decode(original)
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError as error:
        raise projects.ProjectError(f"The edited source contains characters outside its {encoding} encoding.") from error
    projects.check_workspace_size(len(data), total - len(original) + len(data), len(files))
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=project) as temporary:
        staged = Path(temporary) / "source"
        staged.write_bytes(data)
        if _read(path) != original:
            raise projects.ProjectError(stale)
        os.replace(staged, path)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest()}


def save_file(project: Path, relative: str, sha256: str, text: str) -> dict[str, str]:
    path = _source_path(project, relative)
    files, total = _inventory(project / DIRECTORY)
    return save_tree_file(project, path, files, total, relative, sha256, text)

"""Editable native Rust sources owned by a Studio AI project."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile

from . import cpp_workspace, projects


DIRECTORY = "rust"
SCRATCH_TEMPLATE = Path(__file__).with_name("templates") / "scratch-rust"
SCRATCH_SOURCE_LABEL = "From-scratch Rust template"
SCRATCH_TEMPLATE_REVISION = "studio-scratch-rust"
TEMPLATES = ("scratch",)
_SOURCE_EXTENSIONS = frozenset({
    ".c", ".def", ".h", ".in", ".json", ".lock", ".lua", ".md", ".rs", ".toml", ".txt",
})
_IGNORED_DIRECTORIES = frozenset({"target"})
_BUILD_DIRECTORIES = {"build", "dist", "__pycache__"}
_BUILD_FILES: set[str] = set()


def enabled(project: Path) -> bool:
    return os.path.lexists(project / DIRECTORY)


def enable(project: Path, *, template: str = "scratch") -> None:
    """Populate `projects/<AI>/rust/` from Studio's minimal Rust template."""
    if cpp_workspace.enabled(project):
        raise projects.ProjectError("This AI project already uses a C++ source workspace.")
    if template not in TEMPLATES:
        raise projects.ProjectError(f"Unsupported Rust template: {template}")
    destination = projects._unique_child(project, DIRECTORY)
    if not SCRATCH_TEMPLATE.is_dir():
        raise projects.ProjectError("Studio's from-scratch Rust template is missing.")
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=project) as temporary:
        source = Path(temporary) / DIRECTORY
        files = source_files(SCRATCH_TEMPLATE)
        for relative, item in files.items():
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(cpp_workspace._read(item))
        source_files(source)
        projects._unique_child(project, DIRECTORY)
        cpp_workspace._rename_directory(source, destination)


def source_provenance(_project: Path) -> tuple[str, str]:
    return "", SCRATCH_TEMPLATE_REVISION


def _validate_rust_layout(files: dict[str, Path]) -> None:
    if ("Cargo.toml" not in files or not any(key.startswith("data/") for key in files)
            or not any(key.startswith("src/") and path.suffix.lower() == ".rs"
                       for key, path in files.items())):
        raise projects.ProjectError(
            "The rust folder needs Cargo.toml, Rust sources in src/, and data/ build metadata."
        )


def _inventory(root: Path) -> tuple[dict[str, Path], int]:
    return cpp_workspace._inventory_tree(
        root,
        label="Rust",
        directory_name=DIRECTORY,
        extensions=_SOURCE_EXTENSIONS,
        build_directories=_BUILD_DIRECTORIES,
        ignored_directories=_IGNORED_DIRECTORIES,
        build_files=_BUILD_FILES,
        missing_message=f"Create a Rust AI project to populate a regular {DIRECTORY} folder.",
        validate_layout=_validate_rust_layout,
    )


def source_files(root: Path) -> dict[str, Path]:
    return _inventory(root)[0]


def capture(project: Path) -> dict[str, bytes]:
    return cpp_workspace.capture_files(source_files(project / DIRECTORY))


def write_snapshot(contents: dict[str, bytes], archive: Path) -> None:
    cpp_workspace.write_snapshot(contents, archive)


def matches_source_archive(project: Path, archive: Path, *, files: dict[str, Path] | None = None) -> bool:
    """Return whether an AI project's Rust files match a built runtime's source ZIP byte-for-byte."""
    current = source_files(project / DIRECTORY) if files is None else files
    return cpp_workspace.matches_files_archive(current, archive)


def read_file(project: Path, relative: str) -> dict[str, str]:
    path = cpp_workspace._source_path(
        project,
        relative,
        label="Rust",
        directory_name=DIRECTORY,
        extensions=_SOURCE_EXTENSIONS,
        build_directories=_BUILD_DIRECTORIES | _IGNORED_DIRECTORIES,
        build_files=_BUILD_FILES,
    )
    data = cpp_workspace._read(path)
    text, encoding = cpp_workspace._decode(data)
    return {"path": relative, "sha256": hashlib.sha256(data).hexdigest(), "text": text, "encoding": encoding}


def save_file(project: Path, relative: str, sha256: str, text: str) -> dict[str, str]:
    path = cpp_workspace._source_path(
        project,
        relative,
        label="Rust",
        directory_name=DIRECTORY,
        extensions=_SOURCE_EXTENSIONS,
        build_directories=_BUILD_DIRECTORIES | _IGNORED_DIRECTORIES,
        build_files=_BUILD_FILES,
    )
    files, total = _inventory(project / DIRECTORY)
    return cpp_workspace.save_tree_file(project, path, files, total, relative, sha256, text)

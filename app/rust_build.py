"""Studio's local Cargo build recipe for Windows x64 Rust AIs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

from . import native_build, native_runtime, projects


ENGINE = native_build.ENGINE
ENGINE_REVISION = native_build.ENGINE_REVISION
RECIPE = native_runtime.RUST_WINDOWS_X64
BUILD_TIMEOUT = native_build.BUILD_TIMEOUT
MAX_CARGO_JSON_BYTES = 16 * 1024 * 1024
RUST_INSTALL_URL = "https://www.rust-lang.org/tools/install"
_WINDOWS_TARGETS = ("x86_64-pc-windows-msvc", "x86_64-pc-windows-gnu")
_DEFAULT_CARGO_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _probe(args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=4,
        check=False,
        errors="replace",
        env=env,
        creationflags=_DEFAULT_CARGO_FLAGS,
    )


def _sanitized_windows_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip PATH entries containing non-MSVC `link.exe` (e.g. MSYS2/Git usr/bin) on Windows."""
    env = dict(os.environ if base_env is None else base_env)
    if os.name != "nt":
        return env
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    raw_path = env.get(path_key, "")
    if not raw_path:
        return env
    kept: list[str] = []
    for entry in raw_path.split(os.pathsep):
        cleaned = entry.strip()
        if not cleaned:
            continue
        candidate = Path(cleaned) / "link.exe"
        if candidate.is_file():
            normalized = cleaned.replace("/", "\\").casefold()
            # Keep genuine Visual Studio / MSVC / Windows SDK directories; drop POSIX usr/bin shims.
            if "\\usr\\bin" in normalized or "\\msys" in normalized or "\\cygwin" in normalized or "\\gnuwin32" in normalized:
                continue
        kept.append(cleaned)
    env[path_key] = os.pathsep.join(kept)
    return env


def _target_ready(target: str) -> bool:
    try:
        probe = _probe(["rustc", "--print", "target-libdir", "--target", target])
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and bool(probe.stdout.strip())


def _parse_host(verbose_version: str) -> str:
    for line in verbose_version.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    return ""


def _parse_rustc_version(verbose_version: str) -> str:
    first = next((line.strip() for line in verbose_version.splitlines() if line.strip()), "")
    return first


def prerequisites() -> dict:
    result = {
        "ready": False,
        "legacy_ready": False,
        "engine": ENGINE,
        "toolchain": "rust",
        "install_url": RUST_INSTALL_URL,
        "install_command": "winget install --id Rustlang.Rustup --exact" if os.name == "nt" else "",
    }
    if shutil.which("cargo") is None or shutil.which("rustc") is None:
        return {**result, "message": "Install Rust (rustup/cargo) to generate Rust DLLs."}
    try:
        rustc_probe = _probe(["rustc", "-vV"])
        cargo_probe = _probe(["cargo", "--version"])
    except (OSError, subprocess.TimeoutExpired):
        return {**result, "message": "Rust is installed, but Studio could not run rustc or cargo."}
    if rustc_probe.returncode or cargo_probe.returncode:
        return {**result, "message": "Rust is installed, but Studio could not probe rustc or cargo."}
    host = _parse_host(rustc_probe.stdout)
    rustc_version = _parse_rustc_version(rustc_probe.stdout)
    if host in _WINDOWS_TARGETS:
        target = host
        cross_target = ""
    else:
        available = next((candidate for candidate in _WINDOWS_TARGETS if _target_ready(candidate)), "")
        if not available:
            return {
                **result,
                "message": (
                    "Install a Windows x64 Rust target "
                    "(for example: rustup target add x86_64-pc-windows-gnu)."
                ),
            }
        target = available
        cross_target = available
    return {
        **result,
        "ready": True,
        "legacy_ready": True,
        "target": target,
        "cross_target": cross_target,
        "rustc_version": rustc_version,
        "message": f"Rust ready ({rustc_version or target}).",
    }


def _unpack_crate(runtime: native_runtime.Runtime, extracted: Path) -> Path:
    source = runtime.source
    if source is None:
        raise native_build.BuildError("Attach a native source ZIP before building.")
    copy = extracted.parent / "build-source.zip"
    if projects._is_link(source):
        raise native_build.BuildError("The native source ZIP cannot be a link.")
    with source.open("rb") as supplied, copy.open("xb") as snapshot:
        for chunk in iter(lambda: supplied.read(1024 * 1024), b""):
            if snapshot.tell() + len(chunk) > native_runtime.MAX_SOURCE_BYTES:
                raise native_build.BuildError("The native source ZIP exceeds its size limit.")
            snapshot.write(chunk)
    if native_runtime.sha256(copy) != runtime.source_sha256:
        raise native_build.BuildError("The native source ZIP changed. Attach it again before building.")
    extracted.mkdir()
    native_runtime.extract_source(copy, extracted)
    possible = [extracted, *(path for path in extracted.iterdir() if path.is_dir())]
    candidates = [
        path for path in possible
        if (path / "Cargo.toml").is_file() and (path / "src").is_dir()
    ]
    if len(candidates) != 1:
        raise native_build.BuildError("The source ZIP needs one Rust crate with Cargo.toml and src.")
    return candidates[0]


def _extract_cdylib_dll(cargo_json: Path, target_dir: Path) -> Path:
    resolved_target = target_dir.resolve()
    candidates: list[Path] = []
    try:
        lines = cargo_json.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        raise native_build.BuildError(f"Could not read Cargo build metadata: {error}") from error
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("reason") != "compiler-artifact":
            continue
        target = event.get("target")
        crate_types = target.get("crate_types") if isinstance(target, dict) else None
        if not isinstance(crate_types, list) or "cdylib" not in crate_types:
            continue
        filenames = event.get("filenames")
        if not isinstance(filenames, list):
            continue
        for item in filenames:
            if isinstance(item, str) and item.lower().endswith(".dll"):
                candidates.append(Path(item))
    unique = list(dict.fromkeys(candidates))
    if len(unique) != 1:
        raise native_build.BuildError("Cargo build must produce one cdylib SkirmishAI DLL.")
    dll = unique[0]
    if projects._is_link(dll) or not dll.is_file():
        raise native_build.BuildError("Cargo did not produce a regular DLL file.")
    resolved_dll = dll.resolve()
    if not resolved_dll.is_relative_to(resolved_target):
        raise native_build.BuildError("Cargo produced a DLL outside its target directory.")
    return resolved_dll


def build(runtime: native_runtime.Runtime, output: Path, log: Path, *,
          stop: threading.Event, target_cache: Path | None = None) -> dict[str, str]:
    """Build a Rust SkirmishAI source bundle using local Cargo and publish a validated DLL."""
    deadline = time.monotonic() + BUILD_TIMEOUT
    native_build._check_stop(stop, deadline)
    if runtime.recipe != RECIPE:
        raise native_build.BuildError("This native runtime does not use Studio's Rust build recipe.")
    if runtime.engine != ENGINE:
        raise native_build.BuildError(f"This recipe builds against Recoil 2026.09.03 ({ENGINE}).")
    if runtime.dll is not None:
        raise native_build.BuildError("This runtime already supplies a DLL.")
    if os.path.lexists(output):
        raise native_build.BuildError("The DLL staging output already exists.")
    info = prerequisites()
    if not info["ready"]:
        raise native_build.BuildError(info["message"])
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with (tempfile.TemporaryDirectory(prefix=".rust-build-", dir=output.parent) as temporary,
              log.open("wb") as log_file):
            scratch = Path(temporary)
            writer = native_build._BuildLog(log_file)
            crate = _unpack_crate(runtime, scratch / "unpacked")
            if target_cache is not None:
                target_cache.mkdir(parents=True, exist_ok=True)
                if projects._is_link(target_cache):
                    raise native_build.BuildError("The Rust target cache cannot be a link.")
                target_dir = target_cache.resolve()
            else:
                target_dir = (scratch / "target").resolve()
                target_dir.mkdir()
            env = _sanitized_windows_env()
            env["CARGO_TARGET_DIR"] = str(target_dir)
            command = [
                "cargo", "build", "--release",
                "--manifest-path", str(crate / "Cargo.toml"),
                "--message-format=json-render-diagnostics",
            ]
            if info.get("cross_target"):
                command.extend(["--target", info["cross_target"]])
            writer.write(f"Building Rust AI with {info.get('rustc_version') or 'local cargo'}.\n".encode("utf-8"))
            cargo_json = scratch / "cargo.jsonl"
            native_build._require(
                native_build._run(
                    command, writer, stop, deadline,
                    capture=cargo_json, capture_limit=MAX_CARGO_JSON_BYTES,
                    env=env, cwd=crate,
                ),
                "Compiling the Rust AI target",
            )
            built_dll = _extract_cdylib_dll(cargo_json, target_dir)
            staged_dll = scratch / "SkirmishAI.dll"
            shutil.copyfile(built_dll, staged_dll)
            native_runtime.validate_dll(staged_dll)
            digest = native_runtime.sha256(staged_dll)
            native_build._check_stop(stop, deadline)
            writer.write(f"\nBuilt SkirmishAI.dll with SHA-256 {digest}.\n".encode("ascii"))
            staged_dll.rename(output)
    except native_build.BuildError:
        raise
    except (OSError, subprocess.SubprocessError, projects.ProjectError) as error:
        raise native_build.BuildError(f"Cannot build Rust runtime: {error}") from error
    return {
        "recipe": RECIPE,
        "engine": ENGINE,
        "engine_revision": ENGINE_REVISION,
        "compiler_image": f"local:{info.get('rustc_version') or info.get('target') or 'cargo'}",
        "build_type": "Release",
        "source_sha256": runtime.source_sha256,
        "dll_sha256": digest,
    }
